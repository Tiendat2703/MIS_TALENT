"""Build an immutable Finance handoff for one calculated Crisis scenario."""

from __future__ import annotations

from copy import deepcopy
from datetime import date
from typing import Any, Mapping, Sequence

from app.schema.finance_crisis import FinanceCrisisBatchResult
from app.schema.handoff_packs import FinanceBatchPack
from app.tools.writeLogs import (
    finance_baseline_hash,
    verify_finance_baseline_snapshot,
)


def _contract_row(
    rows: list[dict[str, Any]],
    contract_id: str,
) -> dict[str, Any] | None:
    return next(
        (
            row
            for row in rows
            if str(row.get("contract_id") or "") == contract_id
        ),
        None,
    )


def _margin_by_contract(
    margin: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    if not isinstance(margin, Mapping):
        return {}
    rows = margin.get("by_contract")
    if not isinstance(rows, list):
        return {}
    return {
        str(row["contract_id"]): deepcopy(row)
        for row in rows
        if isinstance(row, dict) and row.get("contract_id")
    }


def _order_allocation(
    contract_margin: Mapping[str, Any],
    contract_value: Any,
) -> dict[str, Any]:
    revenue = contract_margin.get("revenue")
    cost = contract_margin.get("cost")
    margin_amount = contract_margin.get("margin_amount")
    margin_rate = contract_margin.get("margin_pct")
    contract_value_number = (
        float(contract_value) if contract_value is not None else None
    )
    revenue_number = float(revenue) if revenue is not None else None
    return {
        "allocated_order_revenue": revenue,
        "allocated_order_cost": cost,
        "allocated_order_margin_amount": margin_amount,
        "allocated_order_margin_rate": margin_rate,
        "allocated_order_ratio": (
            revenue_number / contract_value_number
            if contract_value_number
            and revenue_number is not None
            else None
        ),
        "unallocated_contract_value": (
            max(contract_value_number - revenue_number, 0.0)
            if contract_value_number is not None
            and revenue_number is not None
            else None
        ),
    }


def _portfolio_context(liquidity: Mapping[str, Any]) -> dict[str, Any]:
    months = liquidity.get("by_month")
    month_rows = (
        [row for row in months if isinstance(row, dict)]
        if isinstance(months, list)
        else []
    )
    lowest = min(
        month_rows,
        key=lambda row: float(row.get("projected_closing_cash") or 0.0),
        default=None,
    )
    negative_months = list(liquidity.get("months_negative_cash") or [])
    return {
        "scope": "portfolio",
        "lowest_liquidity_month": (
            lowest.get("month") if lowest is not None else None
        ),
        "projected_closing_cash": (
            lowest.get("projected_closing_cash")
            if lowest is not None
            else None
        ),
        "cash_reserve_minimum": (
            lowest.get("cash_reserve_minimum")
            if lowest is not None
            else None
        ),
        "reserve_gap": (
            lowest.get("reserve_gap") if lowest is not None else None
        ),
        "funding_need": liquidity.get("funding_need"),
        "months_below_reserve": list(
            liquidity.get("months_below_reserve") or []
        ),
        "months_negative_cash": negative_months,
        # Historical Finance packs used this key.
        "negative_cash_months": negative_months,
        "maximum_reserve_gap": liquidity.get("max_reserve_gap"),
    }


def _execution_finance_records(
    details: Mapping[str, Any],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    direct = details.get("execution_finance")
    if isinstance(direct, dict):
        records.append(direct)
    contract_finance = details.get("contract_finance")
    nested = (
        contract_finance.get("execution_finance")
        if isinstance(contract_finance, Mapping)
        else None
    )
    if isinstance(nested, dict) and all(nested is not item for item in records):
        records.append(nested)
    return records


def _metric(mapping: Mapping[str, Any], key: str) -> float:
    try:
        return float(mapping.get(key) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _scenario_finance_status(
    details: Mapping[str, Any],
    contract_margin: Mapping[str, Any],
) -> str | None:
    execution_records = _execution_finance_records(details)
    if not execution_records and details.get("finance_status") is None:
        return None

    execution = execution_records[0] if execution_records else {}
    missing_metrics = execution.get("missing_metrics")
    if isinstance(missing_metrics, list) and missing_metrics:
        return "MISSING_DATA"

    try:
        margin_rate = float(contract_margin.get("margin_pct"))
    except (TypeError, ValueError):
        margin_rate = None
    if margin_rate is not None and margin_rate <= 0:
        return "CRITICAL"

    invoice_totals = execution.get("invoice_totals")
    if not isinstance(invoice_totals, Mapping):
        invoice_totals = details.get("invoice_metrics")
    if not isinstance(invoice_totals, Mapping):
        contract_finance = details.get("contract_finance")
        invoice_totals = (
            contract_finance.get("invoice_metrics")
            if isinstance(contract_finance, Mapping)
            else {}
        )
    if not isinstance(invoice_totals, Mapping):
        invoice_totals = {}

    if (
        _metric(invoice_totals, "overdue_invoice_total") > 0
        or bool(contract_margin.get("below_target"))
    ):
        return "ACTION_REQUIRED"
    if (
        _metric(invoice_totals, "open_receivable_total") > 0
        or _metric(invoice_totals, "not_issued_invoice_total") > 0
    ):
        return "WATCH"
    return "ON_TRACK"


def _scenario_handoff_summary(
    pack: Mapping[str, Any],
    details: Mapping[str, Any],
    *,
    scenario_id: str,
) -> str:
    allocation = details.get("order_allocation")
    margin_rate = (
        allocation.get("allocated_order_margin_rate")
        if isinstance(allocation, Mapping)
        else None
    )
    status = details.get("finance_status")
    return (
        f"Finance scenario {scenario_id} for contract "
        f"{pack.get('contract_id')}: finance_status={status}; "
        f"allocated_order_margin_rate={margin_rate}; "
        f"payment_terms={details.get('payment_terms')}."
    )


def _announced_delivery_slip(
    changes: Sequence[Any],
    *,
    contract_id: str,
    order_contracts: Mapping[str, str],
) -> int | None:
    """Days a Crisis Card pushed this contract's delivery commitment back.

    RR-007 asks ``delivery_delay_days > 7``, but the Risk agent derives that
    metric as "days an unfinished order is past due *as of the reference date*".
    An announced slip lands in the future, so moving a due date later makes the
    order *less* overdue and the rule reads 0 — a 10-day delay produced no
    delivery risk at all. The slip against the baseline commitment is the number
    the rule is actually about, and only the scenario knows it.

    Returns the largest slip in days, or None when nothing moved.
    """
    slips = [days for days, _scope, _record in _announced_delivery_slips(
        changes,
        contract_id=contract_id,
        order_contracts=order_contracts,
    )]
    if not slips:
        return None
    # A pulled-in deadline is not a delay; only a push-back is.
    largest = max(slips)
    return largest if largest > 0 else None


def _announced_delivery_slips(
    changes: Sequence[Any],
    *,
    contract_id: str,
    order_contracts: Mapping[str, str],
) -> list[tuple[int, str, str]]:
    """Every announced slip as ``(days, scope, record_id)``.

    The record matters as much as the number: a penalty clause bites on the value
    of what was delivered late. One order slipping is not the whole contract
    slipping, so the caller must know which it was before pricing it.
    """
    slips: list[tuple[int, str, str]] = []
    for item in changes:
        kind = getattr(item, "target_kind", None)
        if kind not in {"ORDER_DUE_DATE", "CONTRACT_END_DATE"}:
            continue
        target_key = str(getattr(item, "target_key", ""))
        parts = target_key.split(":")
        if len(parts) < 2:
            continue
        record_id = parts[1]
        owner = (
            contract_id
            if kind == "CONTRACT_END_DATE"
            else order_contracts.get(record_id)
        )
        if kind == "CONTRACT_END_DATE" and record_id != contract_id:
            continue
        if owner != contract_id:
            continue
        try:
            before = date.fromisoformat(str(item.baseline_before))
            after = date.fromisoformat(str(item.scenario_after))
        except (TypeError, ValueError):
            continue
        days = (after - before).days
        if days > 0:
            slips.append((days, kind, record_id))
    return slips


def _sync_contract_dates(
    pack: dict[str, Any],
    contract: Mapping[str, Any],
) -> None:
    """Carry a scenario's shifted contract dates into the contract pack.

    A Crisis Card can move ``start_date``/``end_date``. Those land in
    ``baseline_inputs`` only, so without this the pack keeps the baseline dates
    and one scenario reports two different end dates, with ``tenor`` disagreeing
    with both. ``tenor`` follows the same precedence the baseline builder uses:
    an explicit value wins, otherwise it is derived from the two dates.
    """
    for field in ("start_date", "end_date"):
        value = contract.get(field)
        if value is not None:
            pack[field] = value

    explicit_tenor = contract.get("tenor")
    if explicit_tenor:
        pack["tenor"] = str(explicit_tenor)
        return
    start, end = pack.get("start_date"), pack.get("end_date")
    if start and end:
        pack["tenor"] = f"{start} to {end}"


def _scenario_portfolio_handoff_summary(
    *,
    scenario_id: str,
    liquidity: Mapping[str, Any],
    margin: Mapping[str, Any] | None,
) -> str:
    """Restate the portfolio handoff from recalculated figures.

    The baseline summary is LLM prose written against the baseline numbers. Kept
    as-is on a scenario it contradicts ``key_facts`` in the very same pack, which
    is worse than terse: a reader who trusts the sentence gets the pre-crisis
    funding need and margin. Deterministic text cannot drift from the values.
    """
    facts = [
        f"funding_need={liquidity.get('funding_need')}",
        f"max_reserve_gap={liquidity.get('max_reserve_gap')}",
        f"months_below_reserve={len(liquidity.get('months_below_reserve') or [])}",
        f"months_negative_cash={len(liquidity.get('months_negative_cash') or [])}",
    ]
    if isinstance(margin, Mapping):
        facts += [
            f"portfolio_margin_pct={margin.get('portfolio_margin_pct')}",
            f"target_margin_pct={margin.get('target_margin_pct')}",
            f"margin_gap={margin.get('margin_gap')}",
        ]
    return (
        f"Finance scenario {scenario_id} portfolio recalculation: "
        + "; ".join(facts)
        + "."
    )


def _update_key_facts(
    portfolio: dict[str, Any],
    *,
    liquidity: Mapping[str, Any],
    margin: Mapping[str, Any] | None,
) -> None:
    facts = portfolio.get("key_facts")
    if not isinstance(facts, dict):
        facts = {}
        portfolio["key_facts"] = facts
    facts.update({
        "funding_need": liquidity.get("funding_need"),
        "max_reserve_gap": liquidity.get("max_reserve_gap"),
        "reserve_breach_flag": (
            float(liquidity.get("max_reserve_gap") or 0.0) > 0
        ),
        "months_below_reserve": list(
            liquidity.get("months_below_reserve") or []
        ),
        "months_negative_cash": list(
            liquidity.get("months_negative_cash") or []
        ),
    })
    if isinstance(margin, Mapping):
        facts.update({
            "portfolio_margin_pct": margin.get("portfolio_margin_pct"),
            "target_margin_pct": margin.get("target_margin_pct"),
            "margin_gap": margin.get("margin_gap"),
            "margin_below_target": margin.get("margin_pressure_flag"),
            "low_margin_contracts": list(
                margin.get("low_margin_contracts") or []
            ),
        })


def _update_payment_mapping(
    pack: dict[str, Any],
    details: dict[str, Any],
    mapping: Mapping[str, Any],
    *,
    baseline_source: str | None,
) -> None:
    after = mapping.get("funding_term_after")
    before = mapping.get("funding_term_before")
    funding = details.get("funding_need")
    if not isinstance(funding, dict):
        funding = {}
    has_explicit_amount = (
        str(funding.get("requested_amount_source") or "").strip().lower()
        == "contract"
    )
    is_database_baseline = (
        str(baseline_source or "").strip().lower() == "database"
    )
    after_is_unsupported_fallback = (
        isinstance(after, Mapping)
        and after.get("source") == "payment_terms_full_contract_fallback"
        and is_database_baseline
    )
    effective_after = (
        None if after_is_unsupported_fallback else after
    )
    effective_term = (
        effective_after.get("term")
        if isinstance(effective_after, Mapping)
        else None
    )
    effective_percentage = (
        effective_after.get("percentage")
        if isinstance(effective_after, Mapping)
        else None
    )
    funding.update({
        "requested_amount_percentage": effective_percentage,
        "requested_amount_term": effective_term,
        "performance_bond_percentage": (
            effective_percentage
            if effective_term == "performance_bond"
            else None
        ),
    })

    if (
        isinstance(effective_after, Mapping)
        and not has_explicit_amount
    ):
        pack["requested_amount"] = effective_after.get("amount")
        funding.update({
            "requested_amount_source": effective_after.get("source"),
            "requested_amount_status": effective_after.get("status"),
            "requested_amount_formula": effective_after.get("formula"),
        })
    elif (
        not has_explicit_amount
        and isinstance(before, Mapping)
        and str(
        funding.get("requested_amount_source") or ""
        ).startswith("payment_terms")
    ):
        pack["requested_amount"] = None
        funding.update({
            "requested_amount_source": "missing",
            "requested_amount_status": "MISSING",
            "requested_amount_formula": None,
            "requested_amount_percentage": None,
            "requested_amount_term": None,
        })

    details["funding_need"] = funding
    contract_finance = details.get("contract_finance")
    if isinstance(contract_finance, dict):
        contract_finance["funding_need"] = deepcopy(funding)
    for execution_finance in _execution_finance_records(details):
        execution_finance.update({
            "requested_amount": pack.get("requested_amount"),
            "requested_amount_status": funding.get(
                "requested_amount_status"
            ),
        })


def build_scenario_finance_pack(
    baseline_finance_pack: FinanceBatchPack,
    finance_crisis_result: FinanceCrisisBatchResult,
    scenario_id: str,
) -> FinanceBatchPack:
    """Clone and update a FinanceBatchPack from deterministic calculator output."""

    if not scenario_id.strip():
        raise ValueError("scenario_id must not be empty")
    baseline_payload = baseline_finance_pack.model_dump(mode="python")
    baseline_metadata = verify_finance_baseline_snapshot(baseline_payload)
    baseline_hash = baseline_metadata["source_snapshot_hash"]

    scenario_inputs = deepcopy(finance_crisis_result.scenario_inputs)
    scenario_hash = finance_baseline_hash(scenario_inputs)
    liquidity = deepcopy(finance_crisis_result.after.liquidity_analysis)
    margin = deepcopy(finance_crisis_result.after.margin_analysis)
    margins = _margin_by_contract(margin)
    contracts = scenario_inputs.get("contracts")
    contract_rows = (
        [row for row in contracts if isinstance(row, dict)]
        if isinstance(contracts, list)
        else []
    )
    payment_mappings = {
        item.payment_terms.contract_id: item.payment_terms.model_dump(
            mode="python"
        )
        for item in finance_crisis_result.changes
        if item.payment_terms is not None
    }
    baseline_source = baseline_payload["baseline_metadata"].get("source")

    portfolio = deepcopy(baseline_payload["portfolio_analysis"])
    portfolio["liquidity_brief"] = liquidity
    if margin is not None:
        portfolio["margin_analysis"] = margin
    metadata = portfolio.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
        portfolio["metadata"] = metadata
    metadata.update({
        "scenario_id": scenario_id,
        "baseline_session_id": finance_crisis_result.baseline_session_id,
        "baseline_hash": baseline_hash,
        "graph_id": finance_crisis_result.graph_id,
        "calculators_run": list(finance_crisis_result.calculators_run),
        "scenario": scenario_id,
    })
    _update_key_facts(
        portfolio,
        liquidity=liquidity,
        margin=margin,
    )
    portfolio["handoff_summary"] = _scenario_portfolio_handoff_summary(
        scenario_id=scenario_id,
        liquidity=liquidity,
        margin=margin,
    )

    order_contracts = {
        str(row.get("order_id")): str(row.get("contract_id"))
        for row in (scenario_inputs.get("orders") or [])
        if isinstance(row, dict) and row.get("order_id") and row.get("contract_id")
    }

    portfolio_context = _portfolio_context(liquidity)
    for pack in baseline_payload["packs"]:
        contract_id = str(pack["contract_id"])
        details = pack.get("finance_details")
        if not isinstance(details, dict):
            details = {}
            pack["finance_details"] = details

        existing_portfolio = details.get("portfolio_context")
        if isinstance(existing_portfolio, dict):
            existing_portfolio.update(deepcopy(portfolio_context))
        else:
            details["portfolio_context"] = deepcopy(portfolio_context)

        announced = _announced_delivery_slips(
            finance_crisis_result.changes,
            contract_id=contract_id,
            order_contracts=order_contracts,
        )
        if announced:
            pack["delivery_delay_days"] = max(days for days, _, _ in announced)
            # Record what slipped, not just by how much: Risk prices the penalty
            # on the value of the late deliverable, and one late order is not the
            # whole contract running late.
            pack["delivery_slip_scope"] = (
                "CONTRACT"
                if any(kind == "CONTRACT_END_DATE" for _, kind, _ in announced)
                else "ORDER"
            )
            pack["delivery_slip_record_ids"] = sorted({
                record
                for _, kind, record in announced
                if kind == "ORDER_DUE_DATE"
            })

        contract = _contract_row(contract_rows, contract_id)
        if contract is not None:
            _sync_contract_dates(pack, contract)
            if "payment_terms" in contract:
                details["payment_terms"] = contract.get("payment_terms")

        contract_margin = margins.get(contract_id)
        if contract_margin is not None:
            contract_economics = details.get("contract_economics")
            detailed_contract_value = (
                contract_economics.get("contract_value")
                if isinstance(contract_economics, dict)
                else None
            )
            allocation = _order_allocation(
                contract_margin,
                (
                    pack.get("contract_value")
                    if pack.get("contract_value") is not None
                    else detailed_contract_value
                ),
            )
            details["contract_margin"] = deepcopy(contract_margin)
            details["order_allocation"] = deepcopy(allocation)
            contract_finance = details.get("contract_finance")
            if isinstance(contract_finance, dict):
                contract_finance["order_allocation"] = deepcopy(allocation)
            for execution_finance in _execution_finance_records(details):
                execution_finance.update({
                    "allocated_order_revenue": allocation[
                        "allocated_order_revenue"
                    ],
                    "allocated_order_estimated_cost": allocation[
                        "allocated_order_cost"
                    ],
                    "allocated_order_estimated_margin_amount": allocation[
                        "allocated_order_margin_amount"
                    ],
                    "allocated_order_estimated_margin_rate": allocation[
                        "allocated_order_margin_rate"
                    ],
                })
            finance_status = _scenario_finance_status(
                details,
                contract_margin,
            )
            if finance_status is not None:
                details["finance_status"] = finance_status
                for execution_finance in _execution_finance_records(details):
                    execution_finance["finance_status"] = finance_status

        payment_mapping = payment_mappings.get(contract_id)
        if payment_mapping is not None:
            _update_payment_mapping(
                pack,
                details,
                payment_mapping,
                baseline_source=baseline_source,
            )
        pack["handoff_summary"] = _scenario_handoff_summary(
            pack,
            details,
            scenario_id=scenario_id,
        )

        if pack.get("projected_closing_cash") is not None:
            pack["projected_closing_cash"] = portfolio_context[
                "projected_closing_cash"
            ]
        if pack.get("cash_reserve_minimum") is not None:
            pack["cash_reserve_minimum"] = portfolio_context[
                "cash_reserve_minimum"
            ]

    next_metadata = deepcopy(baseline_payload["baseline_metadata"])
    next_metadata.update({
        "source_snapshot_hash": scenario_hash,
        "source": "crisis-scenario",
        "scenario": scenario_id,
        "scenario_id": scenario_id,
        "baseline_session_id": finance_crisis_result.baseline_session_id,
        "baseline_hash": baseline_hash,
        "graph_id": finance_crisis_result.graph_id,
        "calculators_run": list(finance_crisis_result.calculators_run),
        "record_counts": {
            key: len(value)
            for key, value in scenario_inputs.items()
            if isinstance(value, list)
        },
    })

    scenario_pack = FinanceBatchPack.model_validate({
        **baseline_payload,
        "packs": baseline_payload["packs"],
        "portfolio_analysis": portfolio,
        "baseline_inputs": scenario_inputs,
        "baseline_metadata": next_metadata,
    })
    verify_finance_baseline_snapshot(
        scenario_pack.model_dump(mode="python")
    )
    return scenario_pack


__all__ = ["build_scenario_finance_pack"]
