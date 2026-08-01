"""Deterministic tools used at Finance → Risk → Decision boundaries."""

from __future__ import annotations

import asyncio
from datetime import date

from agents import RunContextWrapper, function_tool

from app.Agent.hooks import AppContext
from app.database.context_store import (
    decision_input_payload,
    insert_finance_pack,
    load_finance_pack,
    save_risk_pack,
)
from app.schema.financeAgent import FinanceSynthesis
from app.schema.handoff_packs import FinanceBatchPack, RiskBatchPack
from app.schema.risk_db_models import BankTransaction, OrderRecord
from app.tools.FinanceAgent.data_request import build_data_request_form
from app.tools.RiskAgent.BuildRiskReport import build_risk_pack_impl
from app.tools.writeLogs import build_finance_baseline_snapshot


def _require_session(context: AppContext, session_id: int) -> None:
    if session_id != context.run_id:
        raise PermissionError(
            "Handoff session_id does not match the Runner application context"
        )


def _as_reference_date(value: str | date | None) -> date | None:
    """Normalize the run's as-of date before Risk compares it to due dates.

    ``AppContext.reference_date`` is transported as an ISO string, while the
    risk rules subtract it from ``orders.due_date``. Passing the raw string
    through makes ``delivery_delay_days`` raise on the first unfinished order.
    """

    if value is None or isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"reference_date must be an ISO date, received {value!r}"
        ) from exc


def _risk_source_from_run_data(
    data: dict,
    finance_pack,
    reference_date: str | date | None,
) -> dict:
    bank_fields = set(BankTransaction.model_fields)
    order_fields = set(OrderRecord.model_fields)
    bank_rows = [
        BankTransaction.model_validate({
            key: value for key, value in row.items() if key in bank_fields
        })
        for row in data.get("bank_txn", [])
    ]
    source_ids = {str(value) for value in finance_pack.source_record_ids}
    invoice_ids = {
        value for value in source_ids if value.upper().startswith("INV-")
    }
    contract_bank_rows = [
        row for row in bank_rows
        if row.txn_id in source_ids
        or any(
            invoice_id.casefold() in str(row.description or "").casefold()
            for invoice_id in invoice_ids
        )
    ]
    orders = [
        OrderRecord.model_validate({
            key: value for key, value in row.items() if key in order_fields
        })
        for row in data.get("orders", [])
        if str(row.get("contract_id")) == finance_pack.contract_id
    ]
    return {
        "bank_transactions": contract_bank_rows,
        "portfolio_bank_transactions": bank_rows,
        "orders": orders,
        "reference_date": _as_reference_date(reference_date),
    }


@function_tool
async def prepare_finance_handoff(
    context: RunContextWrapper[AppContext],
    session_id: int,
    contract_ids: list[str],
    handoff_summary: str,
) -> dict:
    """Assemble and persist all canonical Finance packs before handing off.

    The six Finance calculation tools must already have populated the local
    store.  This tool never calculates a missing stage on behalf of the model.
    """
    _require_session(context.context, session_id)
    if contract_ids != context.context.contract_ids:
        raise PermissionError("contract_ids do not match the pipeline batch")

    store = context.context.finance_store
    required = {
        "data",
        "validation",
        "reconciliation",
        "liquidity",
        "invoices",
        "margin",
        "missing",
    }
    missing = sorted(required - set(store))
    if missing:
        raise RuntimeError(
            "Finance analysis is incomplete; missing tool results: "
            + ", ".join(missing)
        )

    from app.Agent.financeAgent import assemble_finance_analysis
    from app.service.finance_handoff import build_finance_handoff

    form = build_data_request_form(store["validation"], str(session_id))
    status = "AWAITING_INPUT" if form.fields else "COMPLETE"
    analysis = assemble_finance_analysis(
        session_id,
        store,
        FinanceSynthesis(handoff_summary=handoff_summary),
        "llm",
        [{"mode": "agentic", "tools_called": sorted(required - {"data"})}],
        form,
        status,
        None,
    )
    packs = [
        build_finance_handoff(contract_id, analysis, store["data"])
        for contract_id in contract_ids
    ]
    # Freeze the date used by the Finance run into the authoritative context.
    # Crisis must never reclassify an invoice against a later date.today().
    invoice_reference_date = (
        context.context.reference_date
        or store["data"].get("invoice_reference_date")
        or date.today().isoformat()
    )
    context.context.reference_date = invoice_reference_date
    store["data"]["invoice_reference_date"] = invoice_reference_date
    baseline_snapshot = build_finance_baseline_snapshot(
        store["data"],
        invoice_reference_date=invoice_reference_date,
    )
    finance_pack = FinanceBatchPack(
        contract_ids=contract_ids,
        packs=packs,
        portfolio_analysis=analysis.model_dump(mode="json"),
        **baseline_snapshot,
    )
    await asyncio.to_thread(insert_finance_pack, session_id, finance_pack)
    store["analysis_pack"] = analysis
    store["finance_pack"] = finance_pack
    return {
        "session_id": session_id,
        "contract_ids": contract_ids,
        "case_count": len(packs),
        "statuses": {
            pack.contract_id: pack.status for pack in packs
        },
        "persisted": True,
    }


@function_tool
async def process_risk_context(
    context: RunContextWrapper[AppContext],
    session_id: int,
) -> dict:
    """Load Finance by id, build Risk deterministically, and persist Risk by id."""
    _require_session(context.context, session_id)
    finance_pack = await asyncio.to_thread(load_finance_pack, session_id)
    source_data = context.context.finance_store.get("data")
    risk_packs = [
        await asyncio.to_thread(
            build_risk_pack_impl,
            pack,
            (
                _risk_source_from_run_data(
                    source_data,
                    pack,
                    context.context.reference_date,
                )
                if isinstance(source_data, dict)
                else None
            ),
        )
        for pack in finance_pack.packs
    ]
    risk_pack = RiskBatchPack(
        contract_ids=finance_pack.contract_ids,
        packs=risk_packs,
    )
    await asyncio.to_thread(save_risk_pack, session_id, risk_pack)
    context.context.finance_store["risk_pack"] = risk_pack
    # Return the exact persisted pack so standalone Risk runs can use it as
    # structured output without reconstructing fields in LLM reasoning.
    return risk_pack.model_dump(mode="json")


@function_tool
async def load_decision_context(
    context: RunContextWrapper[AppContext],
    session_id: int,
) -> dict:
    """Load Finance/Risk and resolve contract amounts from Credit Profile first."""
    _require_session(context.context, session_id)
    from app.service.credit_profile import parse_credit_profile_overrides

    source_data = context.context.finance_store.get("data")
    overrides = (
        parse_credit_profile_overrides(
            source_data.get("credit_profiles"),
            context.context.contract_ids,
        )
        if isinstance(source_data, dict) and "credit_profiles" in source_data
        else None
    )
    return await asyncio.to_thread(
        decision_input_payload,
        session_id,
        credit_profiles_override=overrides,
    )


__all__ = [
    "load_decision_context",
    "prepare_finance_handoff",
    "process_risk_context",
]
