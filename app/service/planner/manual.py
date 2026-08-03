"""Deterministic manual Crisis Card intake that never calls Planner."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from uuid import uuid4

from app.database import planner_store
from app.database.context_store import load_pipeline_context
from app.schema.plannerAgent import (
    CrisisChange,
    CrisisDraft,
    CrisisPlannerOutput,
    ManualDraftCheckRequest,
    ManualDraftCheckResponse,
    ManualPlannerOptions,
    PlannerContractCandidate,
)
from app.service.credit_profile import load_contract_credit_profiles
from app.service.planner.errors import (
    PlannerContractNotFoundError,
    PlannerDraftConflictError,
    PlannerDraftNotFoundError,
)
from app.tools.DecisionAgent.GetBankProduct import load_bank_product_catalog
from app.tools.writeLogs import verify_finance_baseline_snapshot


_PROVINCE_COUNT = re.compile(r"(?<!\d)(\d+)\s*[- ]?province", re.IGNORECASE)


def _candidate(contract_id: str, candidates: list[PlannerContractCandidate]) -> PlannerContractCandidate:
    for item in candidates:
        if item.contract_id.casefold() == contract_id.casefold():
            return item.model_copy(update={"contract_id": item.contract_id})
    raise PlannerContractNotFoundError(contract_id)


def build_manual_options(
    contract_id: str,
    *,
    candidates: list[PlannerContractCandidate],
    baseline_loader,
    baseline_session_resolver,
) -> ManualPlannerOptions:
    contract = _candidate(contract_id.strip(), candidates)
    baseline = baseline_loader(contract.contract_id)
    session_id = baseline_session_resolver(contract.contract_id)
    context = load_pipeline_context(session_id)
    verified = verify_finance_baseline_snapshot(
        context.finance_pack.model_dump(mode="python")
    )
    inputs = context.finance_pack.baseline_inputs
    bank_products = inputs.get("bank_products")
    if not isinstance(bank_products, list):
        bank_products = load_bank_product_catalog()
    profiles = inputs.get("credit_profiles")
    if isinstance(profiles, dict):
        profiles = [
            value.model_dump(mode="json") if hasattr(value, "model_dump") else value
            for value in profiles.values()
        ]
    if not isinstance(profiles, list):
        profiles = [
            profile.model_dump(mode="json")
            for profile in load_contract_credit_profiles(
                [contract.contract_id]
            ).values()
        ]
    months = sorted({
        str(row["month"])
        for row in inputs.get("cashflow", [])
        if isinstance(row, dict) and row.get("month")
    })
    cashflow_rows = [
        dict(row) for row in inputs.get("cashflow", []) if isinstance(row, dict)
    ]
    description = baseline.description or contract.description or ""
    match = _PROVINCE_COUNT.search(description)
    return ManualPlannerOptions(
        contract=contract,
        baseline_session_id=session_id,
        baseline_hash=verified["source_snapshot_hash"],
        contract_baseline=baseline,
        cashflow_months=months,
        cashflow_rows=cashflow_rows,
        bank_products=[dict(row) for row in bank_products if isinstance(row, dict)],
        credit_profiles=[dict(row) for row in profiles if isinstance(row, dict)],
        province_count_suggestion=(int(match.group(1)) if match else None),
    )


_PATH_RULES = {
    "contract.end_date": ({"CONTRACT"}, {"DATE", "DAYS"}, {"SET", "DELAY_BY", "ADVANCE_BY"}),
    "orders.due_date": ({"SPECIFIC_ORDERS"}, {"DATE", "DAYS"}, {"SET", "DELAY_BY", "ADVANCE_BY"}),
    "orders.estimated_cost": ({"REMAINING_ORDERS", "SPECIFIC_ORDERS"}, {"VND", "PERCENT"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
    "cashflow.direct_cost": ({"SPECIFIC_CASHFLOW_MONTHS"}, {"VND", "PERCENT"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
    "contract.payment_terms": ({"CONTRACT"}, {"TEXT", "SCHEDULE"}, {"REPLACE_SCHEDULE"}),
    "invoice.due_date": ({"UNPAID_INVOICES", "SPECIFIC_INVOICES"}, {"DATE", "DAYS"}, {"SET", "DELAY_BY", "ADVANCE_BY"}),
    "bank_product.annual_rate_or_fee": ({"BANK_PRODUCT"}, {"PERCENT", "PERCENTAGE_POINTS"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
    "bank_product.processing_fee_rate": ({"BANK_PRODUCT"}, {"PERCENT", "PERCENTAGE_POINTS"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
    "bank_product.collateral_ratio": ({"BANK_PRODUCT"}, {"PERCENT", "PERCENTAGE_POINTS"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
    "credit_profile.collateral_or_basis": ({"CREDIT_PROFILE"}, {"TEXT", "PERCENT"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
    "scope.number_of_provinces": ({"CONTRACT"}, {"TEXT", "QUANTITY"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
    "scope.number_of_orders": ({"CONTRACT"}, {"TEXT", "QUANTITY"}, {"SET", "INCREASE_BY", "DECREASE_BY"}),
}


def _to_change(item, index: int) -> CrisisChange:
    scopes, units, operations = _PATH_RULES[item.target_path]
    if item.scope not in scopes:
        raise ValueError(
            f"scope {item.scope!r} is invalid for {item.target_path}"
        )
    if item.unit not in units:
        raise ValueError(f"unit {item.unit!r} is invalid for {item.target_path}")
    if item.operation not in operations:
        raise ValueError(
            f"operation {item.operation!r} is invalid for {item.target_path}"
        )
    if item.target_path.endswith(".due_date") or item.target_path == "contract.end_date":
        expected_unit = "DATE" if item.operation == "SET" else "DAYS"
        if item.unit != expected_unit:
            raise ValueError(
                f"{item.operation} on {item.target_path} requires {expected_unit}"
            )
    if item.target_path in {"orders.estimated_cost", "cashflow.direct_cost"}:
        if item.operation == "SET" and item.unit != "VND":
            raise ValueError(f"SET on {item.target_path} requires VND")
    if item.target_path == "contract.payment_terms":
        if item.unit == "SCHEDULE" and not item.payment_schedule:
            raise ValueError("SCHEDULE payment terms require payment_schedule")
        if item.unit == "TEXT" and item.payment_schedule:
            raise ValueError("TEXT payment terms cannot include payment_schedule")
    if item.target_path.startswith("scope.") and item.unit == "TEXT" and item.operation != "SET":
        raise ValueError("text scope changes only support SET")
    if item.target_path == "credit_profile.collateral_or_basis" and item.unit == "TEXT" and item.operation != "SET":
        raise ValueError("text collateral changes only support SET")
    target_field = None
    if item.category == "finance_condition":
        target_field = item.target_path.rsplit(".", 1)[-1]
    return CrisisChange(
        change_id=f"change-{index}",
        category=item.category,
        operation=item.operation,
        value=item.value,
        unit=item.unit,
        scope=item.scope,
        target_record_ids=item.target_record_ids,
        target_path=item.target_path,
        target_field=target_field,
        before_value=item.before_value,
        payment_schedule=item.payment_schedule,
        source_text=item.source_text.strip(),
        confidence=1.0,
    )


def _validate_targets(payload: ManualDraftCheckRequest, options: ManualPlannerOptions) -> None:
    orders = {item.order_id for item in options.contract_baseline.orders}
    invoices = {
        item.invoice_id
        for item in options.contract_baseline.invoices
        if item.paid_date is None
        and str(item.status or "").strip().casefold()
        not in {"paid", "settled", "cancelled", "canceled"}
    }
    months = set(options.cashflow_months)
    product_ids = {
        str(row.get("bank_product_id"))
        for row in options.bank_products
        if row.get("bank_product_id")
    }
    profile_ids = {
        str(row.get("credit_case_id"))
        for row in options.credit_profiles
        if row.get("credit_case_id")
    }
    for item in payload.changes:
        targets = set(item.target_record_ids)
        allowed: set[str] | None = None
        if item.scope == "SPECIFIC_ORDERS":
            allowed = orders
        elif item.scope == "SPECIFIC_INVOICES":
            allowed = invoices
        elif item.scope == "SPECIFIC_CASHFLOW_MONTHS":
            allowed = months
        elif item.scope == "BANK_PRODUCT":
            allowed = product_ids
        elif item.scope == "CREDIT_PROFILE":
            allowed = profile_ids
        if allowed is not None:
            if not targets:
                raise ValueError(f"{item.target_path} requires target records")
            unknown = sorted(targets - allowed)
            if unknown:
                raise ValueError(
                    f"targets are outside the selected baseline: {', '.join(unknown)}"
                )
        if item.target_path == "scope.number_of_orders":
            try:
                before = float(item.before_value)  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ValueError("number_of_orders requires numeric before_value") from exc
            if before != len(orders):
                raise ValueError(
                    "number_of_orders before_value must match the selected baseline"
                )
        if (
            item.target_path == "scope.number_of_provinces"
            and not item.baseline_confirmed
        ):
            raise ValueError(
                "number_of_provinces baseline must be explicitly confirmed"
            )


async def check_manual_draft(
    payload: ManualDraftCheckRequest,
    *,
    candidates: list[PlannerContractCandidate],
    baseline_loader,
    baseline_session_resolver,
) -> ManualDraftCheckResponse:
    from app.service.planner_execution_service import validate_planner_draft_execution

    options = build_manual_options(
        payload.contract_id,
        candidates=candidates,
        baseline_loader=baseline_loader,
        baseline_session_resolver=baseline_session_resolver,
    )
    _validate_targets(payload, options)
    changes = [_to_change(item, index) for index, item in enumerate(payload.changes, 1)]
    existing: CrisisDraft | None = None
    if payload.draft_id:
        try:
            existing = planner_store.load_draft(payload.draft_id)
        except planner_store.PlannerStoreNotFoundError as exc:
            raise PlannerDraftNotFoundError(payload.draft_id) from exc
        if existing.output.status == "CONFIRMED":
            raise PlannerDraftConflictError("confirmed drafts cannot be edited")
        if existing.output.contract_id != options.contract.contract_id:
            raise PlannerDraftConflictError("manual draft contract cannot be changed")
        if payload.expected_version is None or payload.expected_version != existing.version:
            raise PlannerDraftConflictError("manual draft version is stale")

    draft_id = payload.draft_id or f"crisis-{uuid4().hex}"
    output = CrisisPlannerOutput(
        draft_id=draft_id,
        contract_id=options.contract.contract_id,
        status="READY_FOR_CONFIRMATION",
        assistant_message=(
            f"Đã kiểm tra {len(changes)} thay đổi nhập thủ công; "
            "vui lòng xem mapping trước khi xác nhận."
        ),
        changes=changes,
        missing_fields=[],
        requires_confirmation=True,
        input_source="MANUAL_FORM",
    )
    baseline = options.contract_baseline.model_copy(update={
        "checked_baseline_session_id": options.baseline_session_id,
        "checked_baseline_hash": options.baseline_hash,
        "input_source": "MANUAL_FORM",
    })
    now = datetime.now(UTC)
    candidate_draft = CrisisDraft(
        output=output,
        baseline=baseline,
        version=existing.version if existing else 0,
        created_at=existing.created_at if existing else now,
        updated_at=now,
    )
    observed_hash = await validate_planner_draft_execution(
        candidate_draft,
        baseline_session_id=options.baseline_session_id,
    )
    if observed_hash != options.baseline_hash:
        raise PlannerDraftConflictError("Finance baseline changed; check again")
    if existing is None:
        persisted = planner_store.create_draft_with_session_items(
            candidate_draft,
            [{"role": "user", "content": "MANUAL_CRISIS_FORM"}],
        )
    else:
        persisted = planner_store.update_draft(
            output,
            expected_version=existing.version,
            baseline=baseline,
        )
    return ManualDraftCheckResponse(
        draft=persisted.output,
        version=persisted.version,
        baseline_session_id=options.baseline_session_id,
        baseline_hash=options.baseline_hash,
    )


__all__ = ["build_manual_options", "check_manual_draft"]
