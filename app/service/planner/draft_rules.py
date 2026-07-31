"""Pure rules for contract identity and an unbounded change draft."""

from __future__ import annotations

from app.Agent.plannerAgent import find_explicit_contract_ids
from app.schema.plannerAgent import (
    CrisisChange,
    CrisisPlannerOutput,
    PlannerContractBaseline,
    PlannerContractCandidate,
    PlannerContractPayload,
    RoutedPlannerOutput,
)


def _exact_id_message(
    contract_id: str,
    payload: PlannerContractPayload,
) -> str:
    missing = [
        field
        for field in payload.missing_fields
        if field != "contract_id"
    ]
    if missing:
        labels = {
            "category": "loại thay đổi",
            "operation": "cách thay đổi",
            "value": "giá trị thay đổi",
            "unit": "đơn vị",
            "scope": "phạm vi áp dụng",
        }
        key = missing[0].rsplit(".", 1)[-1]
        return (
            f"Đã xác định {contract_id}. "
            f"Bạn vui lòng làm rõ {labels.get(key, 'dữ kiện còn thiếu')}?"
        )
    if payload.changes:
        return (
            f"Đã xác định {contract_id} và lập "
            f"{len(payload.changes)} thay đổi; "
            "vui lòng kiểm tra trước khi xác nhận."
        )
    return (
        f"Đã xác định {contract_id}. Bạn muốn cập nhật thời hạn, "
        "chi phí, thanh toán hay nhu cầu vốn?"
    )


def apply_explicit_contract_identity(
    message: str,
    routed: RoutedPlannerOutput,
    contracts: list[PlannerContractCandidate],
) -> RoutedPlannerOutput:
    if routed.intent != "CONTRACT" or routed.contract_payload is None:
        return routed

    ids = find_explicit_contract_ids(message, contracts)
    if len(ids) != 1:
        return routed

    contract_id = ids[0]
    payload = routed.contract_payload.model_copy(
        update={
            "contract_id": contract_id,
            "contract_match_basis": "EXACT_ID",
            "contract_source_text": contract_id,
            "contract_confidence": 1,
            "missing_fields": [
                field
                for field in routed.contract_payload.missing_fields
                if field != "contract_id"
            ],
        }
    )
    return routed.model_copy(
        update={
            "assistant_message": _exact_id_message(contract_id, payload),
            "contract_payload": payload,
        }
    )


def build_planner_output(
    *,
    draft_id: str,
    contract_id: str,
    payload: PlannerContractPayload,
    assistant_message: str,
) -> CrisisPlannerOutput:
    status = (
        "NEEDS_CLARIFICATION"
        if payload.missing_fields
        else "READY_FOR_CONFIRMATION"
        if payload.changes
        else "COLLECTING"
    )
    return CrisisPlannerOutput(
        draft_id=draft_id,
        contract_id=contract_id,
        status=status,
        assistant_message=assistant_message,
        changes=payload.changes,
        missing_fields=payload.missing_fields,
        requires_confirmation=status == "READY_FOR_CONFIRMATION",
    )


def _merge_changes(
    current: CrisisPlannerOutput,
    incoming: list[CrisisChange],
) -> list[CrisisChange]:
    """Merge by stable change id; category may legitimately repeat.

    The model receives all existing ids in ``BACKEND_CONTEXT``. A same-id,
    same-category response is a correction. A colliding id in another category
    is treated as a newly discovered change, which protects existing mapping
    when a model still starts its local numbering at ``change-1``.
    """
    merged = list(current.changes)
    positions = {change.change_id: index for index, change in enumerate(merged)}
    next_number = max(
        (
            int(change.change_id.removeprefix("change-"))
            for change in merged
        ),
        default=0,
    )
    for change in incoming:
        index = positions.get(change.change_id)
        if index is not None and merged[index].category == change.category:
            merged[index] = change.model_copy(
                update={"change_id": change.change_id}
            )
            continue
        if index is not None:
            same_category = [
                position
                for position, existing in enumerate(merged)
                if existing.category == change.category
            ]
            # Older Planner turns used one id per category. Preserve a clear
            # correction from those turns, while still allowing repeated
            # categories whenever the model provides a fresh id.
            if len(same_category) == 1:
                replace_index = same_category[0]
                merged[replace_index] = change.model_copy(
                    update={"change_id": merged[replace_index].change_id}
                )
                continue
            next_number += 1
            change = change.model_copy(update={"change_id": f"change-{next_number}"})
        else:
            next_number = max(
                next_number,
                int(change.change_id.removeprefix("change-")),
            )
        positions[change.change_id] = len(merged)
        merged.append(change)
    return merged


def normalize_candidate(
    current: CrisisPlannerOutput,
    candidate: CrisisPlannerOutput,
) -> CrisisPlannerOutput:
    changes = _merge_changes(current, candidate.changes)

    missing_fields = [
        field
        for field in candidate.missing_fields
        if field != "change_to_replace"
    ]
    if missing_fields:
        status = "NEEDS_CLARIFICATION"
        message = candidate.assistant_message
    elif changes:
        status = "READY_FOR_CONFIRMATION"
        message = (
            candidate.assistant_message
            if candidate.status == status
            else (
                f"Đã xác định {len(changes)} thay đổi; "
                "vui lòng kiểm tra và xác nhận."
            )
        )
    else:
        status = "COLLECTING"
        message = candidate.assistant_message

    return CrisisPlannerOutput(
        draft_id=current.draft_id,
        contract_id=current.contract_id,
        status=status,
        assistant_message=message,
        changes=changes,
        missing_fields=missing_fields,
        requires_confirmation=status == "READY_FOR_CONFIRMATION",
    )


def resolve_change_targets(
    output: CrisisPlannerOutput,
    baseline: PlannerContractBaseline,
) -> CrisisPlannerOutput:
    """Validate specific record IDs and replace them with canonical IDs."""

    records = {
        "SPECIFIC_ORDERS": {
            item.order_id.casefold(): item.order_id
            for item in baseline.orders
        },
        "SPECIFIC_INVOICES": {
            item.invoice_id.casefold(): item.invoice_id
            for item in baseline.invoices
        },
    }
    resolved_changes = []
    for change in output.changes:
        available = records.get(change.scope)
        if available is None:
            resolved_changes.append(change)
            continue

        resolved_ids = [
            available.get(record_id.casefold())
            for record_id in change.target_record_ids
        ]
        unknown_ids = [
            original
            for original, resolved in zip(
                change.target_record_ids,
                resolved_ids,
                strict=True,
            )
            if resolved is None
        ]
        if unknown_ids:
            raise ValueError(
                f"Records do not belong to {baseline.contract_id}: "
                f"{', '.join(unknown_ids)}"
            )
        resolved_changes.append(
            change.model_copy(update={"target_record_ids": resolved_ids})
        )

    return output.model_copy(update={"changes": resolved_changes})


__all__ = [
    "apply_explicit_contract_identity",
    "build_planner_output",
    "normalize_candidate",
    "resolve_change_targets",
]
