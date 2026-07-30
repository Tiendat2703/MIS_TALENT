"""Pure Planner draft -> immutable run-local scenario materializer."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta
import re
from typing import Any

from app.schema.calculation_graph import ChangeOperation as GraphOperation
from app.schema.finance_crisis import FinanceCrisisRequest
from app.schema.plannerAgent import CrisisChange, CrisisDraft
from app.service.finance_crisis_service import (
    apply_change_value,
    recalculate_finance_crisis,
)

_ROW_KEYS = {
    "contracts": "contract_id",
    "orders": "order_id",
    "invoices": "invoice_id",
    "cashflow": "month",
    "credit_profiles": "credit_case_id",
}
_TABLE_NAMES = {
    "orders": "orders",
    "invoices": "invoice",
    "cashflow": "cashflow",
    "credit_profiles": "credit_profile",
}
_CLOSED_ORDER_STATUSES = {
    "cancelled",
    "canceled",
    "completed",
    "delivered",
    "closed",
}
_PAID_INVOICE_STATUSES = {"paid", "settled", "cancelled", "canceled"}
_CRISIS_FIELDS = {
    "deadline": "deadline_change",
    "cost": "cost_change",
    "payment": "payment_change",
    "funding_need": "finance_condition_change",
}


def _number(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("numeric change value cannot be boolean")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"numeric change value is invalid: {value!r}") from exc


def _iso_date(value: Any, *, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO date") from exc


def _date_after(current: Any, change: CrisisChange) -> str:
    if change.operation == "SET":
        return _iso_date(change.value, field=change.change_id).isoformat()
    days = _number(change.value)
    if not days.is_integer():
        raise ValueError("date shift must use a whole number of days")
    direction = 1 if change.operation == "DELAY_BY" else -1
    return (
        _iso_date(current, field=change.change_id)
        + timedelta(days=direction * int(days))
    ).isoformat()


def _numeric_after(current: Any, change: CrisisChange) -> float:
    operation = {
        "SET": GraphOperation.SET,
        "INCREASE_BY": (
            GraphOperation.INCREASE_PERCENT
            if change.unit == "PERCENT"
            else GraphOperation.ADD
        ),
        "DECREASE_BY": (
            GraphOperation.DECREASE_PERCENT
            if change.unit == "PERCENT"
            else GraphOperation.SUBTRACT
        ),
    }.get(change.operation)
    if operation is None:
        raise ValueError(
            f"{change.operation} cannot be applied to a numeric field"
        )
    return float(
        apply_change_value(current, operation, _number(change.value), change.unit)
    )


def _rows(data: dict[str, Any], section: str) -> list[dict[str, Any]]:
    value = data.get(section)
    if not isinstance(value, list) or not all(
        isinstance(row, dict) for row in value
    ):
        raise ValueError(f"scenario data section {section!r} must be a row list")
    return value


def _one(
    data: dict[str, Any],
    section: str,
    record_id: str,
) -> dict[str, Any]:
    key = _ROW_KEYS[section]
    matches = [
        row for row in _rows(data, section)
        if str(row.get(key)) == record_id
    ]
    if len(matches) != 1:
        raise ValueError(
            f"Expected one {section}.{key}={record_id!r}, found {len(matches)}"
        )
    return matches[0]


def _contract_orders(data: dict[str, Any], contract_id: str) -> list[dict[str, Any]]:
    return [
        row for row in _rows(data, "orders")
        if str(row.get("contract_id")) == contract_id
    ]


def _remaining_orders(
    data: dict[str, Any],
    contract_id: str,
) -> list[dict[str, Any]]:
    return [
        row for row in _contract_orders(data, contract_id)
        if str(row.get("status") or "").strip().casefold()
        not in _CLOSED_ORDER_STATUSES
    ]


def _selected_orders(
    data: dict[str, Any],
    contract_id: str,
    change: CrisisChange,
) -> list[dict[str, Any]]:
    if change.scope == "SPECIFIC_ORDERS":
        rows = [_one(data, "orders", value) for value in change.target_record_ids]
        if any(str(row.get("contract_id")) != contract_id for row in rows):
            raise ValueError("specific order does not belong to the draft contract")
        return rows
    rows = _remaining_orders(data, contract_id)
    if not rows:
        raise ValueError("No remaining order matches the requested change scope")
    return rows


def _selected_invoices(
    data: dict[str, Any],
    contract_id: str,
    change: CrisisChange,
) -> list[dict[str, Any]]:
    contract_order_ids = {
        str(row["order_id"]) for row in _contract_orders(data, contract_id)
    }
    if change.scope == "SPECIFIC_INVOICES":
        rows = [
            _one(data, "invoices", value)
            for value in change.target_record_ids
        ]
        if any(str(row.get("order_id")) not in contract_order_ids for row in rows):
            raise ValueError("specific invoice does not belong to the draft contract")
        return rows
    rows = [
        row for row in _rows(data, "invoices")
        if str(row.get("order_id")) in contract_order_ids
        and row.get("paid_date") is None
        and str(row.get("status") or "").strip().casefold()
        not in _PAID_INVOICE_STATUSES
    ]
    if not rows:
        raise ValueError("No unpaid invoice matches the requested change scope")
    return rows


def _overlay_authoritative_finance_baseline(
    data: dict[str, Any],
    baseline_inputs: dict[str, Any],
) -> None:
    """Overlay persisted Finance fields without losing non-Finance source columns."""

    for section in ("orders", "cashflow"):
        key = _ROW_KEYS[section]
        current = {
            str(row.get(key)): row for row in _rows(data, section)
        }
        baseline_rows = baseline_inputs.get(section)
        if not isinstance(baseline_rows, list):
            raise ValueError(f"Finance baseline is missing {section}")
        for baseline_row in baseline_rows:
            if not isinstance(baseline_row, dict):
                raise ValueError(f"Finance baseline {section} contains invalid rows")
            record_id = str(baseline_row.get(key) or "")
            if record_id not in current:
                raise ValueError(
                    f"Finance baseline {section} record is no longer available: "
                    f"{record_id}"
                )
            current[record_id].update(deepcopy(baseline_row))
    baseline_profile = baseline_inputs.get("profile")
    if isinstance(baseline_profile, dict):
        profile = data.setdefault("profile", {})
        if not isinstance(profile, dict):
            raise ValueError("scenario data profile must be an object")
        profile.update(deepcopy(baseline_profile))


def _overlay_planner_baseline(
    data: dict[str, Any],
    draft: CrisisDraft,
) -> None:
    """Restore the compact source fields captured when the draft was created."""

    baseline = draft.baseline.model_dump(mode="json")
    contract = _one(data, "contracts", draft.output.contract_id)
    contract.update({
        key: value
        for key, value in baseline.items()
        if key not in {"orders", "invoices", "funding_requests"}
    })
    for section, rows in (
        ("orders", baseline["orders"]),
        ("invoices", baseline["invoices"]),
    ):
        key = _ROW_KEYS[section]
        for row in rows:
            _one(data, section, str(row[key])).update(row)


def _seed_credit_profiles(data: dict[str, Any], draft: CrisisDraft) -> None:
    data["credit_profiles"] = [
        {
            **item.model_dump(mode="json"),
            "company_id": None,
            "eligibility_score": None,
            "precheck_note": None,
        }
        for item in draft.baseline.funding_requests
    ]


def _cashflow_income_delta(
    data: dict[str, Any],
    deltas: dict[str, float],
) -> None:
    cumulative = 0.0
    for row in sorted(_rows(data, "cashflow"), key=lambda item: str(item["month"])):
        month = str(row["month"])
        exact = round(deltas.get(month, 0.0), 2)
        cumulative = round(cumulative + exact, 2)
        if exact:
            row["expected_cash_in"] = round(
                float(row["expected_cash_in"]) + exact,
                2,
            )
        if cumulative:
            row["projected_closing_cash"] = round(
                float(row["projected_closing_cash"]) + cumulative,
                2,
            )


def _apply_deadline(data: dict[str, Any], contract_id: str, change: CrisisChange) -> None:
    if change.scope == "CONTRACT":
        contract = _one(data, "contracts", contract_id)
        contract["end_date"] = _date_after(contract.get("end_date"), change)
        return
    for order in _selected_orders(data, contract_id, change):
        order["due_date"] = _date_after(order.get("due_date"), change)


def _graph_numeric_operation(change: CrisisChange) -> GraphOperation:
    return {
        "SET": GraphOperation.SET,
        "INCREASE_BY": (
            GraphOperation.INCREASE_PERCENT
            if change.unit == "PERCENT"
            else GraphOperation.ADD
        ),
        "DECREASE_BY": (
            GraphOperation.DECREASE_PERCENT
            if change.unit == "PERCENT"
            else GraphOperation.SUBTRACT
        ),
    }[change.operation]


def _apply_cost(
    data: dict[str, Any],
    contract_id: str,
    change: CrisisChange,
    *,
    baseline_session_id: int,
    graph_id: str,
) -> None:
    for order in list(_selected_orders(data, contract_id, change)):
        result = recalculate_finance_crisis(
            FinanceCrisisRequest.model_validate({
                "baseline_session_id": baseline_session_id,
                "graph_id": graph_id,
                "change": {
                    "change_id": change.change_id,
                    "target_key": (
                        f"order:{order['order_id']}:estimated_cost"
                    ),
                    "operation": _graph_numeric_operation(change),
                    "value": _number(change.value),
                    "unit": change.unit,
                    "crisis_field": "cost_change",
                    "source_text": change.source_text,
                    "parse_confidence": change.confidence,
                },
            }),
            baseline_inputs=data,
        )
        data.clear()
        data.update(result.scenario_inputs)


def _apply_payment(
    data: dict[str, Any],
    contract_id: str,
    change: CrisisChange,
) -> None:
    if change.unit == "SCHEDULE" or change.operation == "REPLACE_SCHEDULE":
        contract = _one(data, "contracts", contract_id)
        contract["payment_terms"] = str(change.value)
        return

    invoices = _selected_invoices(data, contract_id, change)
    deltas: dict[str, float] = {}
    for invoice in invoices:
        amount = float(invoice.get("invoice_amount") or 0)
        old_due = _iso_date(invoice.get("due_date"), field="invoice.due_date")
        old_month = old_due.strftime("%Y-%m")
        if change.unit in {"DATE", "DAYS"}:
            new_due = _date_after(invoice.get("due_date"), change)
            new_month = new_due[:7]
            invoice["due_date"] = new_due
            if new_month != old_month:
                deltas[old_month] = deltas.get(old_month, 0.0) - amount
                deltas[new_month] = deltas.get(new_month, 0.0) + amount
        else:
            new_amount = _numeric_after(amount, change)
            if new_amount < 0:
                raise ValueError("invoice_amount cannot be negative")
            invoice["invoice_amount"] = new_amount
            deltas[old_month] = (
                deltas.get(old_month, 0.0) + new_amount - amount
            )
    _cashflow_income_delta(data, deltas)


def _apply_funding(
    data: dict[str, Any],
    contract_id: str,
    change: CrisisChange,
) -> None:
    profiles = _rows(data, "credit_profiles")
    if len(profiles) > 1:
        raise ValueError("Planner baseline contains ambiguous funding requests")
    if not profiles:
        profiles.append({
            "credit_case_id": f"SCENARIO-{contract_id}",
            "company_id": None,
            "request_type": None,
            "requested_amount": None,
            "tenor": None,
            "collateral_or_basis": contract_id,
            "eligibility_score": None,
            "precheck_note": None,
            "approval_status": None,
        })
    profile = profiles[0]
    contract = _one(data, "contracts", contract_id)

    if change.unit == "VND" or change.unit == "PERCENT":
        current = profile.get("requested_amount")
        if current is None and change.operation != "SET":
            raise ValueError(
                "funding amount must exist before a relative change"
            )
        new_value = _numeric_after(current or 0, change)
        if new_value <= 0:
            raise ValueError("requested_amount must be greater than zero")
        profile["requested_amount"] = new_value
        contract["requested_amount"] = new_value
    elif change.unit == "MONTHS":
        operand = int(_number(change.value))
        if change.operation == "SET":
            months = operand
        else:
            match = re.search(r"\d+", str(profile.get("tenor") or ""))
            if match is None:
                raise ValueError(
                    "funding tenor must exist before a relative change"
                )
            current_months = int(match.group())
            months = (
                current_months + operand
                if change.operation == "INCREASE_BY"
                else current_months - operand
            )
        if months <= 0:
            raise ValueError("funding tenor must be greater than zero")
        profile["tenor"] = f"{months} months"
        contract["tenor"] = profile["tenor"]
    else:
        if change.operation != "SET":
            raise ValueError("text funding changes require operation=SET")
        profile["request_type"] = str(change.value)
        contract["funding_need_type"] = str(change.value)


def _table_name(section: str, column: str) -> str:
    if section == "contracts" and column in {
        "requested_amount",
        "tenor",
        "funding_need_type",
    }:
        return "run_local_contract"
    if section == "contracts":
        return "contract"
    return _TABLE_NAMES[section]


def _diff_rows(
    before: dict[str, Any],
    after: dict[str, Any],
    change: CrisisChange,
    *,
    draft: CrisisDraft,
    baseline_session_id: int,
    baseline_hash: str,
) -> list[dict[str, Any]]:
    audits: list[dict[str, Any]] = []
    for section, key in _ROW_KEYS.items():
        before_rows = {
            str(row.get(key)): row for row in _rows(before, section)
        }
        after_rows = {
            str(row.get(key)): row for row in _rows(after, section)
        }
        for record_id in sorted(set(before_rows) | set(after_rows)):
            before_row = before_rows.get(record_id, {})
            after_row = after_rows.get(record_id, {})
            for column in sorted(set(before_row) | set(after_row)):
                if column == key:
                    continue
                old = before_row.get(column)
                new = after_row.get(column)
                if old == new:
                    continue
                audits.append({
                    "draft_id": draft.output.draft_id,
                    "baseline_session_id": baseline_session_id,
                    "contract_id": draft.output.contract_id,
                    "change_id": change.change_id,
                    "crisis_field": _CRISIS_FIELDS[change.category],
                    "business_field": change.category,
                    "target_table": _table_name(section, column),
                    "target_record_id": record_id,
                    "target_column": column,
                    "operation": change.operation,
                    "unit": change.unit,
                    "requested_value": change.value,
                    "before_value": old,
                    "after_value": new,
                    "source_text": change.source_text,
                    "parse_confidence": change.confidence,
                    "baseline_hash": baseline_hash,
                })
    return audits


def materialize_planner_scenario(
    draft: CrisisDraft,
    source_data: dict[str, Any],
    *,
    baseline_inputs: dict[str, Any],
    baseline_hash: str,
    baseline_session_id: int,
    scenario_id: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply at most two confirmed changes without mutating source/master data."""

    if draft.output.status != "CONFIRMED":
        raise ValueError("Planner draft must be CONFIRMED before execution")
    data = deepcopy(source_data)
    _overlay_planner_baseline(data, draft)
    _overlay_authoritative_finance_baseline(data, baseline_inputs)
    _one(data, "contracts", draft.output.contract_id)
    _seed_credit_profiles(data, draft)
    audits: list[dict[str, Any]] = []
    graph_id = f"PLANNER-{draft.output.draft_id}-v{draft.version}"

    for change in draft.output.changes:
        before = deepcopy(data)
        if change.category == "deadline":
            _apply_deadline(data, draft.output.contract_id, change)
        elif change.category == "cost":
            _apply_cost(
                data,
                draft.output.contract_id,
                change,
                baseline_session_id=baseline_session_id,
                graph_id=graph_id,
            )
        elif change.category == "payment":
            _apply_payment(data, draft.output.contract_id, change)
        else:
            _apply_funding(data, draft.output.contract_id, change)
        change_audits = _diff_rows(
            before,
            data,
            change,
            draft=draft,
            baseline_session_id=baseline_session_id,
            baseline_hash=baseline_hash,
        )
        if not change_audits:
            raise ValueError(
                f"{change.change_id} does not change any scenario field"
            )
        audits.extend(change_audits)

    data["source"] = "crisis-scenario"
    data["scenario"] = scenario_id
    return data, audits


__all__ = ["materialize_planner_scenario"]
