"""Apply ``finance_condition_change`` to the terms Decision still chooses from.

Sheet ``17_CRISIS_CARD_TEMPLATE`` maps this crisis field to "bank product or
credit profile" and to the Decision & Partner agent.  The overlay is therefore
written into the scenario Finance snapshot — never into master data — so the
Decision stage re-ranks options against the announced conditions while the
baseline session keeps its original terms.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

from app.schema.calculation_graph import ChangeOperation
from app.schema.crisis_condition import (
    CREDIT_PROFILE_TEXT_FIELDS,
    CrisisConditionChange,
    CrisisConditionOutcome,
)

BANK_PRODUCT_SECTION = "bank_products"
CREDIT_PROFILE_SECTION = "credit_profiles"

_BANK_PRODUCT_ID = "bank_product_id"
_CREDIT_PROFILE_ID = "credit_case_id"
# Ratios and scores are stored in 0-1 form by the organizer's data pack.
_UNIT_INTERVAL_FIELDS = frozenset(("collateral_ratio", "eligibility_score"))

ProductLoader = Callable[[], list[dict[str, Any]]]
ProfileLoader = Callable[[Sequence[str]], Mapping[str, Any]]


def _json_number(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    return value


def _rows(value: Any, section: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(
        isinstance(row, dict) for row in value
    ):
        raise ValueError(f"scenario snapshot section {section} is invalid")
    return deepcopy(value)


def _profile_rows(profiles: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Serialize contract-scoped credit profiles without losing identity."""

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for profile in profiles.values():
        payload = (
            profile.model_dump(mode="python")
            if hasattr(profile, "model_dump")
            else dict(profile)
        )
        row = {key: _json_number(value) for key, value in payload.items()}
        case_id = str(row.get(_CREDIT_PROFILE_ID) or "")
        if not case_id or case_id in seen:
            continue
        seen.add(case_id)
        rows.append(row)
    return rows


def resolve_condition_sections(
    baseline_inputs: Mapping[str, Any],
    contract_ids: Sequence[str],
    *,
    load_products: ProductLoader,
    load_profiles: ProfileLoader,
) -> dict[str, list[dict[str, Any]]]:
    """Return the condition rows this scenario may override.

    A baseline snapshot that already carries the sections is authoritative; an
    older snapshot is completed from the current catalog so a Crisis run never
    silently drops a condition Decision would otherwise read.
    """

    products = baseline_inputs.get(BANK_PRODUCT_SECTION)
    profiles = baseline_inputs.get(CREDIT_PROFILE_SECTION)
    return {
        BANK_PRODUCT_SECTION: (
            _rows(products, BANK_PRODUCT_SECTION)
            if products is not None
            else [
                {key: _json_number(value) for key, value in row.items()}
                for row in load_products()
            ]
        ),
        CREDIT_PROFILE_SECTION: (
            _rows(profiles, CREDIT_PROFILE_SECTION)
            if profiles is not None
            else _profile_rows(load_profiles(list(contract_ids)))
        ),
    }


def _numeric(value: Any, *, label: str) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} has no numeric baseline")
    if isinstance(value, Decimal):
        return float(value)
    if not isinstance(value, (int, float)):
        raise ValueError(f"{label} has no numeric baseline")
    return float(value)


def _apply_value(
    before: Any,
    change: CrisisConditionChange,
    *,
    label: str,
) -> Any:
    """Apply one condition operation.

    ``PERCENTAGE_POINTS`` operands are already normalized to the field's own
    scale by the Planner adapter, so an absolute move stays absolute here.
    """

    if change.operation is ChangeOperation.REPLACE:
        if not isinstance(change.value, str) or not change.value.strip():
            raise ValueError(f"{label} replacement must be text")
        return change.value.strip()

    current = _numeric(before, label=label)
    operand = _numeric(change.value, label=f"{label} change value")
    if change.operation is ChangeOperation.SET:
        result = operand
    elif change.operation is ChangeOperation.ADD:
        result = current + operand
    elif change.operation is ChangeOperation.SUBTRACT:
        result = current - operand
    elif change.operation is ChangeOperation.INCREASE_PERCENT:
        result = current * (1.0 + operand / 100.0)
    elif change.operation is ChangeOperation.DECREASE_PERCENT:
        result = current * (1.0 - operand / 100.0)
    else:
        raise ValueError(
            f"{change.operation.value} cannot be applied to {label}"
        )

    result = round(result, 6)
    if result < 0:
        raise ValueError(f"{label} cannot become negative")
    if change.target_field in _UNIT_INTERVAL_FIELDS and result > 1:
        raise ValueError(
            f"{label} must stay between 0 and 1; a ratio uses 0-1 form"
        )
    return result


def _selected_rows(
    rows: list[dict[str, Any]],
    change: CrisisConditionChange,
    *,
    id_field: str,
) -> list[dict[str, Any]]:
    by_id = {
        str(row.get(id_field) or ""): row
        for row in rows
        if row.get(id_field)
    }
    if change.target_record_ids:
        missing = sorted(set(change.target_record_ids) - set(by_id))
        if missing:
            raise ValueError(
                f"{change.change_id} targets unknown {id_field}: "
                + ", ".join(missing)
            )
        return [by_id[record_id] for record_id in sorted(change.target_record_ids)]

    selected = [
        row
        for row in rows
        if change.target_field in row and row[change.target_field] is not None
    ]
    if not selected:
        raise ValueError(
            f"{change.change_id} has no row carrying "
            f"{change.target_field} in the selected baseline"
        )
    return selected


def apply_condition_changes(
    sections: Mapping[str, list[dict[str, Any]]],
    changes: Sequence[CrisisConditionChange],
) -> tuple[dict[str, list[dict[str, Any]]], list[CrisisConditionOutcome]]:
    """Overlay every condition change and return the before/after evidence."""

    updated = {
        BANK_PRODUCT_SECTION: deepcopy(
            list(sections.get(BANK_PRODUCT_SECTION) or [])
        ),
        CREDIT_PROFILE_SECTION: deepcopy(
            list(sections.get(CREDIT_PROFILE_SECTION) or [])
        ),
    }
    outcomes: list[CrisisConditionOutcome] = []
    for change in changes:
        if change.target == "BANK_PRODUCT":
            rows = updated[BANK_PRODUCT_SECTION]
            id_field = _BANK_PRODUCT_ID
        else:
            rows = updated[CREDIT_PROFILE_SECTION]
            id_field = _CREDIT_PROFILE_ID
        if not rows:
            raise ValueError(
                f"{change.change_id} has no {change.target} row in the "
                "selected baseline"
            )

        changed_any = False
        for row in _selected_rows(rows, change, id_field=id_field):
            record_id = str(row.get(id_field) or "")
            label = f"{record_id}.{change.target_field}"
            before = _json_number(row.get(change.target_field))
            if before is None and change.target_field in CREDIT_PROFILE_TEXT_FIELDS:
                raise ValueError(f"{label} has no baseline text")
            after = _apply_value(before, change, label=label)
            row[change.target_field] = after
            changed_any = changed_any or after != before
            outcomes.append(
                CrisisConditionOutcome(
                    change_id=change.change_id,
                    planner_change_id=change.planner_change_id,
                    target=change.target,
                    record_id=record_id,
                    target_field=change.target_field,
                    before_value=before,
                    after_value=after,
                )
            )
        if not changed_any:
            raise ValueError(
                f"{change.change_id} does not change any "
                f"{change.target_field} value"
            )
    return updated, outcomes


__all__ = [
    "BANK_PRODUCT_SECTION",
    "CREDIT_PROFILE_SECTION",
    "apply_condition_changes",
    "resolve_condition_sections",
]
