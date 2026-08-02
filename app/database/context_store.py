"""Deterministic persistence for the Finance → Risk → Decision handoff channel."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from threading import RLock
from typing import Any

from pydantic import Field

from app.database.repository import query_db, transaction_cursor
from app.schema.decisionAgent import DecisionBatchOutput
from app.schema.handoff_packs import (
    FinanceBatchPack,
    FinanceFeaturePack,
    RiskBatchPack,
    StrictModel,
)
from app.service.credit_profile import (
    credit_profile_payload,
    load_contract_credit_profiles,
    resolve_contract_funding_need,
)
from app.service.decision_financing import build_product_financing_scenarios
from app.tools.DecisionAgent.GetBankProduct import load_bank_product_catalog
from app.tools.writeLogs import verify_finance_baseline_snapshot


class PipelineContextRecord(StrictModel):
    session_id: int = Field(gt=0)
    finance_pack: FinanceBatchPack
    risk_pack: RiskBatchPack | None = None
    decision_pack: DecisionBatchOutput | None = None


_ACTIVE_STAGED_SESSION_ID: ContextVar[int | None] = ContextVar(
    "active_staged_pipeline_session_id",
    default=None,
)
_STAGED_CONTEXTS: dict[int, PipelineContextRecord] = {}
_STAGED_CONTEXTS_LOCK = RLock()


def stage_pipeline_context(
    session_id: int,
    finance_pack: FinanceBatchPack,
) -> PipelineContextRecord:
    """Create an in-process handoff buffer without writing ``public.context``."""

    if session_id <= 0:
        raise ValueError("session_id must be greater than zero")
    record = PipelineContextRecord(
        session_id=session_id,
        finance_pack=finance_pack.model_copy(deep=True),
    )
    with _STAGED_CONTEXTS_LOCK:
        existing = _STAGED_CONTEXTS.get(session_id)
        if (
            existing is not None
            and existing.finance_pack != record.finance_pack
        ):
            raise ValueError(
                f"Staged pipeline context already exists: session_id={session_id}"
            )
        _STAGED_CONTEXTS[session_id] = existing or record
        return _STAGED_CONTEXTS[session_id].model_copy(deep=True)


def stage_complete_pipeline_context(
    session_id: int,
    finance_pack: FinanceBatchPack,
    risk_pack: RiskBatchPack,
    decision_pack: DecisionBatchOutput,
) -> PipelineContextRecord:
    """Restore a complete scenario context for an approval continuation."""

    if session_id <= 0:
        raise ValueError("session_id must be greater than zero")
    if risk_pack.contract_ids != finance_pack.contract_ids:
        raise ValueError("RiskBatchPack contracts do not match FinanceBatchPack")
    returned_ids = [item.contract_id for item in decision_pack.decisions]
    if returned_ids != finance_pack.contract_ids:
        raise ValueError("DecisionPack contracts do not match FinanceBatchPack")
    record = PipelineContextRecord(
        session_id=session_id,
        finance_pack=finance_pack.model_copy(deep=True),
        risk_pack=risk_pack.model_copy(deep=True),
        decision_pack=decision_pack.model_copy(deep=True),
    )
    with _STAGED_CONTEXTS_LOCK:
        if session_id in _STAGED_CONTEXTS:
            raise ValueError(
                f"Staged pipeline context already exists: session_id={session_id}"
            )
        _STAGED_CONTEXTS[session_id] = record
        return record.model_copy(deep=True)


@contextmanager
def activate_staged_pipeline_context(session_id: int):
    """Route context-store reads/writes for this task to the local buffer."""

    with _STAGED_CONTEXTS_LOCK:
        if session_id not in _STAGED_CONTEXTS:
            raise LookupError(
                f"Staged pipeline context not found: session_id={session_id}"
            )
    token = _ACTIVE_STAGED_SESSION_ID.set(session_id)
    try:
        yield
    finally:
        _ACTIVE_STAGED_SESSION_ID.reset(token)


def get_staged_pipeline_context(session_id: int) -> PipelineContextRecord:
    with _STAGED_CONTEXTS_LOCK:
        record = _STAGED_CONTEXTS.get(session_id)
        if record is None:
            raise LookupError(
                f"Staged pipeline context not found: session_id={session_id}"
            )
        return record.model_copy(deep=True)


def discard_staged_pipeline_context(session_id: int) -> None:
    with _STAGED_CONTEXTS_LOCK:
        _STAGED_CONTEXTS.pop(session_id, None)


def _active_staged_context(
    session_id: int,
) -> PipelineContextRecord | None:
    if _ACTIVE_STAGED_SESSION_ID.get() != session_id:
        return None
    with _STAGED_CONTEXTS_LOCK:
        return _STAGED_CONTEXTS.get(session_id)


def validate_pipeline_schema() -> None:
    """Fail fast before a run can mix bigint context ids with legacy UUID logs."""
    rows = query_db(
        """
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND (
              (table_name = 'context' AND column_name = 'session_id')
              OR (table_name = 'LogsAgent' AND column_name = 'id')
          )
        """
    )
    observed = {
        (row["table_name"], row["column_name"]): row["data_type"]
        for row in rows or []
    }
    expected = {
        ("context", "session_id"): "bigint",
        ("LogsAgent", "id"): "bigint",
    }
    if observed != expected:
        raise RuntimeError(
            "Pipeline database schema is not ready for one bigint id. Apply "
            "supabase/migrations/202607180001_unify_pipeline_session_id.sql. "
            f"Observed={observed}"
        )


def allocate_session_id() -> int:
    """Reserve the bigint identity before any pipeline agent starts."""
    rows = query_db(
        "SELECT nextval(pg_get_serial_sequence('public.context', 'session_id')) "
        "AS session_id"
    )
    if not rows:
        raise RuntimeError("Could not allocate a pipeline session id")
    session_id = int(rows[0]["session_id"])
    if session_id <= 0:
        raise RuntimeError("Database returned an invalid pipeline session id")
    return session_id


def insert_finance_pack(session_id: int, finance_pack: FinanceBatchPack) -> None:
    """Finance owns row creation; rerunning Finance resets downstream packs."""
    rows = query_db(
        """
        INSERT INTO public.context (session_id, finance_pack, risk_pack, decision_pack)
        VALUES (%s, %s::json, NULL, NULL)
        ON CONFLICT (session_id) DO UPDATE SET
            finance_pack = EXCLUDED.finance_pack,
            risk_pack = NULL,
            decision_pack = NULL
        RETURNING session_id
        """,
        (session_id, finance_pack.model_dump_json()),
    )
    if not rows or int(rows[0]["session_id"]) != session_id:
        raise RuntimeError("Finance handoff was not persisted")


def load_pipeline_context(session_id: int) -> PipelineContextRecord:
    staged = _active_staged_context(session_id)
    if staged is not None:
        return staged.model_copy(deep=True)
    rows = query_db(
        """
        SELECT session_id, finance_pack, risk_pack, decision_pack
        FROM public.context
        WHERE session_id = %s
        """,
        (session_id,),
    )
    if not rows:
        raise LookupError(f"Pipeline context not found: session_id={session_id}")
    return PipelineContextRecord.model_validate(rows[0])


def load_finance_pack(session_id: int) -> FinanceBatchPack:
    return load_pipeline_context(session_id).finance_pack


def load_latest_baseline_session_id(contract_id: str | None = None) -> int:
    """Return the newest completed pipeline run usable as a Crisis baseline.

    Scenario rows written by a Crisis run also carry all three packs, so they
    are excluded by their Finance provenance: a crisis must always compare
    against a real pipeline run, never against another scenario.

    ``contract_id`` restricts the search to runs whose Finance pack is actually
    scoped to that contract. Without it the newest run wins even when it covers
    a different contract, which then fails deep inside the Crisis adapter with
    no indication that the baseline choice was the problem.
    """

    normalized_contract_id = (contract_id or "").strip()
    filters = ""
    params: tuple[Any, ...] = ()
    if normalized_contract_id:
        # ``finance_pack`` is a json column and ``?`` exists only on jsonb.
        filters = "AND (finance_pack::jsonb) -> 'contract_ids' ? %s"
        params = (normalized_contract_id,)

    rows = query_db(
        f"""
        SELECT session_id
        FROM public.context
        WHERE finance_pack IS NOT NULL
          AND risk_pack IS NOT NULL
          AND decision_pack IS NOT NULL
          AND COALESCE(
                finance_pack -> 'baseline_metadata' ->> 'source', ''
              ) <> 'crisis-scenario'
          {filters}
        ORDER BY session_id DESC
        LIMIT 1
        """,
        params,
    )
    if not rows:
        if normalized_contract_id:
            raise LookupError(
                "No completed pipeline context covers contract "
                f"{normalized_contract_id}; run the pipeline for it before "
                "confirming a Crisis Card"
            )
        raise LookupError(
            "No completed pipeline context is available as a Crisis baseline"
        )
    return int(rows[0]["session_id"])


def backfill_finance_baseline(
    session_id: int,
    *,
    baseline_inputs: Mapping[str, Any],
    baseline_metadata: Mapping[str, Any],
) -> FinanceBatchPack:
    """Attach a verified baseline to one legacy context row exactly once.

    The row lock prevents two Crisis commands from observing an empty baseline
    and overwriting each other. Existing or partially populated baselines are
    never replaced because their original provenance must remain auditable.
    """

    if session_id <= 0:
        raise ValueError("session_id must be greater than zero")

    inputs = deepcopy(dict(baseline_inputs))
    metadata = deepcopy(dict(baseline_metadata))
    verify_finance_baseline_snapshot({
        "baseline_inputs": inputs,
        "baseline_metadata": metadata,
    })

    with transaction_cursor() as cursor:
        cursor.execute(
            """
            SELECT finance_pack
            FROM public.context
            WHERE session_id = %s
            FOR UPDATE
            """,
            (session_id,),
        )
        row = cursor.fetchone()
        if not row:
            raise LookupError(
                f"Pipeline context not found: session_id={session_id}"
            )

        finance_pack = FinanceBatchPack.model_validate(
            _as_json_obj(row["finance_pack"])
        )
        if finance_pack.baseline_inputs or finance_pack.baseline_metadata:
            raise ValueError(
                "Finance baseline already exists or is partially populated; "
                "refusing to overwrite it"
            )

        finance_pack.baseline_inputs = inputs
        finance_pack.baseline_metadata = metadata
        cursor.execute(
            """
            UPDATE public.context
            SET finance_pack = %s::json
            WHERE session_id = %s
            RETURNING session_id
            """,
            (finance_pack.model_dump_json(), session_id),
        )
        saved = cursor.fetchone()
        if not saved or int(saved["session_id"]) != session_id:
            raise RuntimeError("Finance baseline backfill was not persisted")

    return finance_pack


def _as_json_obj(value: Any) -> Any:
    """Cột json có thể về dạng dict hoặc chuỗi tùy driver — chuẩn hóa về object."""
    if isinstance(value, str):
        import json

        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return value


def fetch_context_rows(limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    """Đọc THÔ mọi row context (không ép schema), mới nhất trước.

    Trả nguyên finance/risk/decision pack dạng dict để lớp trên tự bung — chịu được
    cả schema batch mới lẫn pack phẳng cũ, nên KHÔNG bỏ sót hợp đồng nào đã chạy.
    """
    rows = query_db(
        """
        SELECT session_id, finance_pack, risk_pack, decision_pack
        FROM public.context
        ORDER BY session_id DESC
        LIMIT %s OFFSET %s
        """,
        (max(1, limit), max(0, offset)),
    )
    return [
        {
            "session_id": int(row["session_id"]),
            "finance_pack": _as_json_obj(row["finance_pack"]),
            "risk_pack": _as_json_obj(row["risk_pack"]),
            "decision_pack": _as_json_obj(row["decision_pack"]),
        }
        for row in rows or []
    ]


def fetch_context_row(session_id: int) -> dict[str, Any] | None:
    """Đọc THÔ một run theo id (không ép schema). None nếu không có."""
    staged = _active_staged_context(session_id)
    if staged is not None:
        return staged.model_dump(mode="json")
    rows = query_db(
        """
        SELECT session_id, finance_pack, risk_pack, decision_pack
        FROM public.context
        WHERE session_id = %s
        """,
        (session_id,),
    )
    if not rows:
        return None
    row = rows[0]
    return {
        "session_id": int(row["session_id"]),
        "finance_pack": _as_json_obj(row["finance_pack"]),
        "risk_pack": _as_json_obj(row["risk_pack"]),
        "decision_pack": _as_json_obj(row["decision_pack"]),
    }


def count_pipeline_contexts() -> int:
    """Tổng số run đã lưu trong bảng context (cho phân trang dashboard)."""
    rows = query_db("SELECT count(*) AS n FROM public.context")
    return int(rows[0]["n"]) if rows else 0


def list_pipeline_contexts(limit: int = 100, offset: int = 0) -> list[PipelineContextRecord]:
    """Đọc nhiều run, mới nhất trước (session_id lớn hơn = mới hơn).

    Row nào sai schema thì bỏ qua (không làm hỏng cả danh sách dashboard).
    """
    rows = query_db(
        """
        SELECT session_id, finance_pack, risk_pack, decision_pack
        FROM public.context
        ORDER BY session_id DESC
        LIMIT %s OFFSET %s
        """,
        (max(1, limit), max(0, offset)),
    )
    records: list[PipelineContextRecord] = []
    for row in rows or []:
        try:
            records.append(PipelineContextRecord.model_validate(row))
        except Exception as exc:  # row cũ/lệch schema -> bỏ qua, ghi log gọn một dòng
            print(
                "[context_store] skip legacy/malformed context row "
                f"session_id={row.get('session_id')} ({type(exc).__name__})"
            )
    return records


def load_decision_inputs(session_id: int) -> tuple[FinanceBatchPack, RiskBatchPack]:
    record = load_pipeline_context(session_id)
    if record.risk_pack is None:
        raise LookupError(f"RiskPack is not ready for session_id={session_id}")
    return record.finance_pack, record.risk_pack


def save_risk_pack(session_id: int, risk_pack: RiskBatchPack) -> None:
    finance_pack = load_finance_pack(session_id)
    if risk_pack.contract_ids != finance_pack.contract_ids:
        raise ValueError("RiskBatchPack contracts do not match FinanceBatchPack")
    staged = _active_staged_context(session_id)
    if staged is not None:
        with _STAGED_CONTEXTS_LOCK:
            staged.risk_pack = risk_pack.model_copy(deep=True)
            staged.decision_pack = None
        return
    rows = query_db(
        """
        UPDATE public.context
        SET risk_pack = %s::json
        WHERE session_id = %s
          AND finance_pack IS NOT NULL
        RETURNING session_id
        """,
        (
            risk_pack.model_dump_json(),
            session_id,
        ),
    )
    if not rows:
        raise LookupError(
            f"Context {session_id} does not match RiskBatchPack contracts"
        )


def save_decision_pack(
    session_id: int,
    decision_pack: DecisionBatchOutput,
    *,
    credit_profiles_override: dict[str, Any] | None = None,
) -> None:
    record = load_pipeline_context(session_id)
    finance_pack = record.finance_pack
    expected_contract_ids = finance_pack.contract_ids
    returned_ids = [item.contract_id for item in decision_pack.decisions]
    if returned_ids != expected_contract_ids:
        raise ValueError(
            "DecisionPack must contain all context contracts in order: "
            f"expected={expected_contract_ids}, returned={returned_ids}"
        )
    from app.service.decision_guard import (
        validate_decision_finance_consistency,
        validate_decision_risk_policy,
    )

    credit_profiles = (
        credit_profiles_override
        if credit_profiles_override is not None
        else load_contract_credit_profiles(finance_pack.contract_ids)
    )
    validate_decision_finance_consistency(
        decision_pack,
        finance_pack,
        credit_profiles,
    )
    if record.risk_pack is None:
        raise LookupError(f"RiskPack is not ready for session_id={session_id}")
    validate_decision_risk_policy(decision_pack, record.risk_pack)
    staged = _active_staged_context(session_id)
    if staged is not None:
        with _STAGED_CONTEXTS_LOCK:
            staged.decision_pack = decision_pack.model_copy(deep=True)
        return
    rows = query_db(
        """
        UPDATE public.context
        SET decision_pack = %s::json
        WHERE session_id = %s
          AND risk_pack IS NOT NULL
        RETURNING session_id
        """,
        (decision_pack.model_dump_json(), session_id),
    )
    if not rows:
        raise LookupError(f"Context {session_id} is not ready for a DecisionPack")


def decision_input_payload(
    session_id: int,
    *,
    credit_profiles_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    finance_pack, risk_pack = load_decision_inputs(session_id)
    risk_by_contract = {pack.contract_id: pack for pack in risk_pack.packs}
    credit_profiles = (
        credit_profiles_override
        if credit_profiles_override is not None
        else load_contract_credit_profiles(finance_pack.contract_ids)
    )
    product_catalog: list[dict[str, Any]] | None = None
    portfolio_finance = deepcopy(finance_pack.portfolio_analysis)
    reconciliation = portfolio_finance.get("bank_reconciliation_summary")
    if isinstance(reconciliation, dict) and "confirmed_cash_total" in reconciliation:
        reconciliation["confirmed_invoice_collections"] = reconciliation.pop(
            "confirmed_cash_total"
        )

    def build_case(pack: FinanceFeaturePack) -> dict[str, Any]:
        nonlocal product_catalog
        details = pack.finance_details or {}
        contract_lifecycle = str(details.get("contract_lifecycle") or "UNKNOWN")
        assessment_type = str(
            details.get("financial_assessment_type")
            or details.get("assessment_type")
            or "NEW_CONTRACT_REVIEW"
        )
        finance_payload = pack.model_dump(mode="json")
        # Decision receives the explicitly scoped replacement below.  Removing
        # the legacy aggregate prevents its generic ``revenue`` field from being
        # mistaken for the authoritative full contract value.
        payload_details = finance_payload.get("finance_details") or {}
        payload_details.pop("contract_margin", None)
        profile = credit_profiles.get(pack.contract_id)
        funding_need = resolve_contract_funding_need(
            pack,
            profile,
        )
        requested_amount = (
            funding_need.get("requested_amount") if funding_need else None
        )
        contract_financials = {
            "contract_value": pack.contract_value,
            "expected_gross_margin_rate": (
                details.get("contract_economics") or {}
            ).get("expected_gross_margin_rate"),
            "expected_gross_margin_amount": (
                details.get("contract_economics") or {}
            ).get("expected_gross_margin_amount"),
            "order_allocation": details.get("order_allocation"),
        }
        if requested_amount is not None and product_catalog is None:
            product_catalog = load_bank_product_catalog()
        financing_scenarios = build_product_financing_scenarios(
            requested_amount=requested_amount,
            contract_financials=contract_financials,
            products=product_catalog or [],
        )
        return {
            "contract_lifecycle": contract_lifecycle,
            "assessment_type": assessment_type,
            "finance": finance_payload,
            "risk": risk_by_contract[pack.contract_id].model_dump(mode="json"),
            "credit_profile": credit_profile_payload(profile),
            "contract_financials": contract_financials,
            "execution_finance": details.get("execution_finance"),
            "portfolio_context": details.get("portfolio_context"),
            "funding_need": funding_need,
            "product_search": {
                "requested_amount": requested_amount,
                "payment_terms": details.get("payment_terms"),
                "tenor": pack.tenor,
                "financing_scenarios": financing_scenarios,
                "financing_scenario_note": (
                    "Each scenario is calculated deterministically on a one-year "
                    "full-drawdown basis plus a one-time processing fee. Match the "
                    "selected bank_product_id exactly and do not recalculate."
                    if financing_scenarios
                    else (
                        "No scenario is available because requested_amount is missing."
                        if requested_amount is None
                        else "No bank products are available for scenario calculation."
                    )
                ),
            },
            "scope_rules": [
                "contract_value is the authoritative full contract value",
                "order_allocation contains order-scoped amounts only",
                "portfolio_finance metrics apply to the whole company, not this contract",
                "credit_profile requested_amount has priority for an explicitly referenced contract",
                "contract funding need is used only when no contract-scoped credit_profile exists",
                "Finance owns requested_amount; Decision must not change it",
                "Decision chooses the banking form and product from product_search.payment_terms and requested_amount",
                "funding_need.amount_status=MISSING means bank precheck must not run",
                *(
                    [
                        "ACTIVE means an ongoing-contract review, not a new acceptance decision",
                        "execution_finance contains only current contract-scoped database facts and deterministic calculations",
                        "portfolio_context is company-level context and must not be attributed to this contract",
                        "missing or unavailable execution metrics must stay missing; do not estimate them",
                        "the review may recommend actions but must not update source business records or make a final decision",
                        "an ACTIVE review may propose a bank product and create a pending precheck request only when requested_amount is authoritative and concrete",
                        "an ACTIVE review must never execute a bank API before human confirmation of the amount and data-sharing permission",
                    ]
                    if contract_lifecycle == "ACTIVE"
                    else []
                ),
            ],
        }

    return {
        "session_id": session_id,
        "contract_ids": finance_pack.contract_ids,
        "portfolio_finance": portfolio_finance,
        "portfolio_scope_note": (
            "portfolio_finance contains whole-company metrics. In particular, "
            "liquidity_brief.funding_need is not a contract bond/credit amount, and "
            "bank_reconciliation_summary.confirmed_invoice_collections is confirmed "
            "invoice collections rather than the company's available cash balance."
        ),
        "credit_profile_lookup": {
            "source_table": "credit_profile",
            "contract_link": "exact contract id in collateral_or_basis",
            "matched_contract_ids": sorted(credit_profiles),
            "fallback": (
                "Use the contract's own funding need only when no contract-scoped "
                "credit_profile row exists."
            ),
        },
        "cases": [build_case(pack) for pack in finance_pack.packs],
    }


__all__ = [
    "PipelineContextRecord",
    "activate_staged_pipeline_context",
    "allocate_session_id",
    "backfill_finance_baseline",
    "count_pipeline_contexts",
    "decision_input_payload",
    "discard_staged_pipeline_context",
    "fetch_context_row",
    "fetch_context_rows",
    "get_staged_pipeline_context",
    "insert_finance_pack",
    "list_pipeline_contexts",
    "load_decision_inputs",
    "load_finance_pack",
    "load_latest_baseline_session_id",
    "load_pipeline_context",
    "save_decision_pack",
    "save_risk_pack",
    "stage_complete_pipeline_context",
    "stage_pipeline_context",
    "validate_pipeline_schema",
]
