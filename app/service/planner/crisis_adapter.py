"""Map one confirmed Planner draft to graph-addressable Finance changes."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Any

from app.schema.calculation_graph import ChangeOperation, CrisisField
from app.schema.crisis_condition import CrisisConditionChange
from app.schema.crisis_scenario import CrisisBatchScenarioCreateRequest
from app.schema.finance_crisis import (
    FinanceCrisisChange,
)
from app.schema.handoff_packs import FinanceBatchPack
from app.schema.plannerAgent import CrisisChange, CrisisDraft
from app.service.finance_crisis_service import apply_change_value


_CLOSED_ORDER_STATUSES = {
    "cancelled",
    "canceled",
    "completed",
    "delivered",
    "closed",
}
_PAID_INVOICE_STATUSES = {"paid", "settled", "cancelled", "canceled"}
# Units that make a payment card about *how much* arrives rather than *when*.
_AMOUNT_UNITS = {"PERCENT", "VND"}


def _as_date(value: Any, *, label: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"{label} is not an ISO date: {value!r}") from exc


def _number(value: str | float, *, change_id: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{change_id} value must be numeric")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{change_id} value must be numeric") from exc
    if not math.isfinite(result):
        raise ValueError(f"{change_id} value must be finite")
    return result


def _cost_operation(change: CrisisChange) -> ChangeOperation:
    if change.operation == "SET":
        return ChangeOperation.SET
    if change.operation == "INCREASE_BY":
        return (
            ChangeOperation.INCREASE_PERCENT
            if change.unit == "PERCENT"
            else ChangeOperation.ADD
        )
    if change.operation == "DECREASE_BY":
        return (
            ChangeOperation.DECREASE_PERCENT
            if change.unit == "PERCENT"
            else ChangeOperation.SUBTRACT
        )
    raise ValueError(
        f"{change.change_id} uses unsupported cost operation "
        f"{change.operation!r}"
    )


def _baseline_rows(
    finance_pack: FinanceBatchPack,
    section: str,
) -> list[dict[str, Any]]:
    value = finance_pack.baseline_inputs.get(section)
    if not isinstance(value, list) or not all(
        isinstance(row, dict) for row in value
    ):
        raise ValueError(
            f"selected Finance baseline is missing {section}"
        )
    return value


def _selected_cost_orders(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[dict[str, Any]]:
    contract_orders = [
        row
        for row in _baseline_rows(finance_pack, "orders")
        if str(row.get("contract_id") or "") == contract_id
    ]
    by_id = {
        str(row["order_id"]): row
        for row in contract_orders
        if row.get("order_id")
    }
    if change.scope == "SPECIFIC_ORDERS":
        missing = sorted(set(change.target_record_ids) - set(by_id))
        if missing:
            raise ValueError(
                "cost target does not belong to the selected contract/baseline: "
                + ", ".join(missing)
            )
        selected = [by_id[record_id] for record_id in change.target_record_ids]
    elif change.scope in {"CONTRACT", "REMAINING_ORDERS"}:
        selected = [
            row
            for row in contract_orders
            if str(row.get("status") or "").strip().casefold()
            not in _CLOSED_ORDER_STATUSES
        ]
    else:
        raise ValueError(
            f"{change.change_id} uses unsupported cost scope {change.scope!r}"
        )
    if not selected:
        raise ValueError(
            f"{change.change_id} has no matching order in the selected baseline"
        )
    return sorted(selected, key=lambda row: str(row["order_id"]))


def _cost_changes(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[FinanceCrisisChange]:
    operation = _cost_operation(change)
    value = _number(change.value, change_id=change.change_id)
    if change.scope == "SPECIFIC_CASHFLOW_MONTHS":
        invalid_months = [
            month
            for month in change.target_record_ids
            if re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month) is None
        ]
        if invalid_months:
            raise ValueError(
                "cashflow target months must use YYYY-MM: "
                + ", ".join(invalid_months)
            )
        cashflow = {
            str(row["month"]): row
            for row in _baseline_rows(finance_pack, "cashflow")
            if row.get("month")
        }
        missing = sorted(set(change.target_record_ids) - set(cashflow))
        if missing:
            raise ValueError(
                "cashflow target does not belong to the selected baseline: "
                + ", ".join(missing)
            )
        changes: list[FinanceCrisisChange] = []
        for month in sorted(change.target_record_ids):
            before = cashflow[month].get("direct_cost")
            after = apply_change_value(
                before,
                operation,
                value,
                change.unit,
            )
            if after == before:
                raise ValueError(
                    f"{change.change_id} does not change cashflow {month}"
                )
            target_key = f"cashflow:{month}:direct_cost"
            changes.append(
                FinanceCrisisChange(
                    change_id=f"{change.change_id}::{target_key}",
                    planner_change_id=change.change_id,
                    target_key=target_key,
                    operation=operation,
                    value=value,
                    unit=change.unit,
                    crisis_field=CrisisField.COST,
                    source_text=change.source_text,
                    parse_confidence=change.confidence,
                )
            )
        return changes

    changes: list[FinanceCrisisChange] = []
    for order in _selected_cost_orders(
        change,
        contract_id=contract_id,
        finance_pack=finance_pack,
    ):
        order_id = str(order["order_id"])
        before = order.get("estimated_cost")
        after = apply_change_value(
            before,
            operation,
            value,
            change.unit,
        )
        if after == before:
            raise ValueError(
                f"{change.change_id} does not change order {order_id}"
            )
        target_key = f"order:{order_id}:estimated_cost"
        changes.append(
            FinanceCrisisChange(
                change_id=f"{change.change_id}::{target_key}",
                planner_change_id=change.change_id,
                target_key=target_key,
                operation=operation,
                value=value,
                unit=change.unit,
                crisis_field=CrisisField.COST,
                source_text=change.source_text,
                parse_confidence=change.confidence,
            )
        )
    return changes


def _payment_terms_change(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> FinanceCrisisChange:
    if (
        change.operation != "REPLACE_SCHEDULE"
        or change.unit not in {"SCHEDULE", "TEXT"}
        or change.scope != "CONTRACT"
    ):
        raise ValueError(
            "MVP payment_change only supports replacing "
            "contract payment_terms"
        )
    contracts = _baseline_rows(finance_pack, "contracts")
    matches = [
        row
        for row in contracts
        if str(row.get("contract_id") or "") == contract_id
    ]
    if len(matches) != 1:
        raise ValueError(
            "payment target does not belong to the selected contract/baseline"
        )
    before = matches[0].get("payment_terms")
    if not isinstance(change.value, str):
        raise ValueError("payment_terms replacement must be text")
    after = change.value.strip()
    if not isinstance(before, str) or not before.strip():
        raise ValueError(
            f"contract {contract_id} has no payment_terms baseline"
        )
    if not after:
        raise ValueError("payment_terms replacement must not be empty")
    if after == before:
        raise ValueError(
            f"{change.change_id} does not change contract payment_terms"
        )
    target_key = f"contract:{contract_id}:payment_terms"
    return FinanceCrisisChange(
        change_id=f"{change.change_id}::{target_key}",
        planner_change_id=change.change_id,
        target_key=target_key,
        operation=ChangeOperation.REPLACE,
        value=after,
        unit="TEXT",
        crisis_field=CrisisField.PAYMENT,
        source_text=change.source_text,
        parse_confidence=change.confidence,
    )


def _invoice_is_unpaid(invoice: dict[str, Any]) -> bool:
    return (
        invoice.get("paid_date") is None
        and str(invoice.get("status") or "").strip().casefold()
        not in _PAID_INVOICE_STATUSES
    )


def _selected_payment_invoices(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[dict[str, Any]]:
    order_ids = {
        str(row.get("order_id") or "")
        for row in _baseline_rows(finance_pack, "orders")
        if str(row.get("contract_id") or "") == contract_id
    }
    invoices = [
        row
        for row in _baseline_rows(finance_pack, "invoices")
        if str(row.get("order_id") or "") in order_ids
    ]
    by_id = {
        str(row["invoice_id"]): row
        for row in invoices
        if row.get("invoice_id")
    }
    if change.scope == "SPECIFIC_INVOICES":
        missing = sorted(set(change.target_record_ids) - set(by_id))
        if missing:
            raise ValueError(
                "invoice target does not belong to the selected "
                "contract/baseline: "
                + ", ".join(missing)
            )
        selected = [by_id[invoice_id] for invoice_id in change.target_record_ids]
        closed = [
            str(invoice["invoice_id"])
            for invoice in selected
            if not _invoice_is_unpaid(invoice)
        ]
        if closed:
            raise ValueError(
                "invoice due-date change requires unpaid invoices: "
                + ", ".join(sorted(closed))
            )
    elif change.scope in {"UNPAID_INVOICES", "CONTRACT"}:
        # "Thanh toán hợp đồng chậm 30 ngày" moves every receipt still open on
        # that contract, mirroring how CONTRACT scope works for cost.
        selected = [invoice for invoice in invoices if _invoice_is_unpaid(invoice)]
    else:
        raise ValueError(
            f"{change.change_id} uses unsupported payment scope "
            f"{change.scope!r}"
        )
    if not selected:
        raise ValueError(
            f"{change.change_id} has no unpaid invoice in the selected baseline"
        )
    return sorted(selected, key=lambda invoice: str(invoice["invoice_id"]))


def _invoice_due_date_changes(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[FinanceCrisisChange]:
    if change.operation in {"DELAY_BY", "ADVANCE_BY"}:
        if change.unit != "DAYS":
            raise ValueError("invoice due-date shift must use unit DAYS")
        days = _number(change.value, change_id=change.change_id)
        if days < 0:
            raise ValueError("invoice due-date shift value cannot be negative")
        operation = ChangeOperation.SHIFT_DATE
        value = days if change.operation == "DELAY_BY" else -days
        unit = "DAYS"
    elif change.operation == "SET":
        if change.unit != "DATE" or not isinstance(change.value, str):
            raise ValueError("invoice due-date SET must use an ISO DATE value")
        operation = ChangeOperation.SET
        value = change.value
        unit = "DATE"
    else:
        raise ValueError(
            "invoice due-date change only supports DELAY_BY, ADVANCE_BY or SET"
        )

    return [
        FinanceCrisisChange(
            change_id=f"{change.change_id}::invoice:{invoice['invoice_id']}:due_date",
            planner_change_id=change.change_id,
            target_key=f"invoice:{invoice['invoice_id']}:due_date",
            operation=operation,
            value=value,
            unit=unit,
            crisis_field=CrisisField.PAYMENT,
            source_text=change.source_text,
            parse_confidence=change.confidence,
        )
        for invoice in _selected_payment_invoices(
            change,
            contract_id=contract_id,
            finance_pack=finance_pack,
        )
    ]


def _invoice_amount_changes(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[FinanceCrisisChange]:
    """A customer collecting short on the invoices still open.

    ``allowed_change_type`` for ``payment_change`` includes a percentage, and the
    only percentage 07_INVOICES can carry is the share of an invoiced amount that
    actually arrives. The receipt keeps its month; what lands in it shrinks.
    """
    operation = _cost_operation(change)
    value = _number(change.value, change_id=change.change_id)
    if value < 0:
        raise ValueError(
            f"{change.change_id} invoice amount value cannot be negative"
        )
    return [
        FinanceCrisisChange(
            change_id=(
                f"{change.change_id}::invoice:{invoice['invoice_id']}"
                ":invoice_amount"
            ),
            planner_change_id=change.change_id,
            target_key=f"invoice:{invoice['invoice_id']}:invoice_amount",
            operation=operation,
            value=value,
            unit=change.unit,
            crisis_field=CrisisField.PAYMENT,
            source_text=change.source_text,
            parse_confidence=change.confidence,
        )
        for invoice in _selected_payment_invoices(
            change,
            contract_id=contract_id,
            finance_pack=finance_pack,
        )
    ]


def _payment_changes(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[FinanceCrisisChange]:
    # A percentage or an amount on a payment card is about how much of the
    # invoice arrives; days and dates are about when. Route on the unit rather
    # than on wording, so a new phrasing of the same fact still lands right.
    if change.unit in _AMOUNT_UNITS:
        return _invoice_amount_changes(
            change,
            contract_id=contract_id,
            finance_pack=finance_pack,
        )
    if (
        change.operation == "REPLACE_SCHEDULE"
        and change.unit in {"SCHEDULE", "TEXT"}
        and change.scope == "CONTRACT"
    ):
        return [
            _payment_terms_change(
                change,
                contract_id=contract_id,
                finance_pack=finance_pack,
            )
        ]
    return _invoice_due_date_changes(
        change,
        contract_id=contract_id,
        finance_pack=finance_pack,
    )


def _date_operation(change: CrisisChange) -> tuple[ChangeOperation, Any, str]:
    """Return the graph operation for one delivery-date movement."""

    if change.operation in {"DELAY_BY", "ADVANCE_BY"}:
        if change.unit != "DAYS":
            raise ValueError(
                f"{change.change_id} date shift must use unit DAYS"
            )
        days = _number(change.value, change_id=change.change_id)
        if days < 0:
            raise ValueError(
                f"{change.change_id} date shift value cannot be negative"
            )
        return (
            ChangeOperation.SHIFT_DATE,
            days if change.operation == "DELAY_BY" else -days,
            "DAYS",
        )
    if change.operation == "SET":
        if change.unit != "DATE" or not isinstance(change.value, str):
            raise ValueError(
                f"{change.change_id} date SET must use an ISO DATE value"
            )
        return ChangeOperation.SET, change.value, "DATE"
    raise ValueError(
        f"{change.change_id} uses unsupported deadline operation "
        f"{change.operation!r}"
    )


def _selected_deadline_orders(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[dict[str, Any]]:
    contract_orders = [
        row
        for row in _baseline_rows(finance_pack, "orders")
        if str(row.get("contract_id") or "") == contract_id
    ]
    by_id = {
        str(row["order_id"]): row
        for row in contract_orders
        if row.get("order_id")
    }
    if change.scope == "SPECIFIC_ORDERS":
        missing = sorted(set(change.target_record_ids) - set(by_id))
        if missing:
            raise ValueError(
                "deadline target does not belong to the selected "
                "contract/baseline: " + ", ".join(missing)
            )
        selected = [by_id[record_id] for record_id in change.target_record_ids]
    else:
        selected = [
            row
            for row in contract_orders
            if str(row.get("status") or "").strip().casefold()
            not in _CLOSED_ORDER_STATUSES
        ]
    if not selected:
        raise ValueError(
            f"{change.change_id} has no open order in the selected baseline"
        )
    return sorted(selected, key=lambda row: str(row["order_id"]))


def _deadline_changes(
    change: CrisisChange,
    *,
    contract_id: str,
    finance_pack: FinanceBatchPack,
) -> list[FinanceCrisisChange]:
    """Map a deadline_change onto contract or order delivery dates.

    ``CONTRACT`` moves the contract end date, which is the commitment Risk
    scores for penalty exposure. Order-level scopes move the order due dates.
    """

    operation, value, unit = _date_operation(change)
    if change.scope == "CONTRACT":
        contracts = _baseline_rows(finance_pack, "contracts")
        matches = [
            row
            for row in contracts
            if str(row.get("contract_id") or "") == contract_id
        ]
        if len(matches) != 1:
            raise ValueError(
                "deadline target does not belong to the selected "
                "contract/baseline"
            )
        if matches[0].get("end_date") is None:
            raise ValueError(
                f"contract {contract_id} has no end_date baseline"
            )
        target_key = f"contract:{contract_id}:end_date"
        return [
            FinanceCrisisChange(
                change_id=f"{change.change_id}::{target_key}",
                planner_change_id=change.change_id,
                target_key=target_key,
                operation=operation,
                value=value,
                unit=unit,
                crisis_field=CrisisField.DEADLINE,
                source_text=change.source_text,
                parse_confidence=change.confidence,
            )
        ]

    resolved: list[FinanceCrisisChange] = []
    for order in _selected_deadline_orders(
        change,
        contract_id=contract_id,
        finance_pack=finance_pack,
    ):
        order_id = str(order["order_id"])
        if order.get("due_date") is None:
            raise ValueError(f"order {order_id} has no due_date baseline")
        target_key = f"order:{order_id}:due_date"
        resolved.append(
            FinanceCrisisChange(
                change_id=f"{change.change_id}::{target_key}",
                planner_change_id=change.change_id,
                target_key=target_key,
                operation=operation,
                value=value,
                unit=unit,
                crisis_field=CrisisField.DEADLINE,
                source_text=change.source_text,
                parse_confidence=change.confidence,
            )
        )
        resolved.extend(
            _receipt_follow_on(
                change,
                order_id=order_id,
                order_due_date=order["due_date"],
                operation=operation,
                value=value,
                unit=unit,
                finance_pack=finance_pack,
            )
        )
    return resolved


def _receipt_follow_on(
    change: CrisisChange,
    *,
    order_id: str,
    order_due_date: Any,
    operation: ChangeOperation,
    value: Any,
    unit: str,
    finance_pack: FinanceBatchPack,
) -> list[FinanceCrisisChange]:
    """Move the receipt that a delivery date governs, when one is identifiable.

    07_INVOICES links an invoice to its order by ``order_id``, and for CON-004 the
    monthly cash-in figures in 09_CASHFLOW equal those invoice amounts exactly, so
    a later delivery genuinely bills later. Only an invoice still marked
    ``Not issued`` moves: one already sent to the customer left OPC's control, and
    a paid one is history. An order with no invoice row yields nothing here — the
    scenario reports that its receipt effect could not be quantified rather than
    inferring one from a matching amount.
    """

    invoices = [
        row
        for row in _baseline_rows(finance_pack, "invoices")
        if str(row.get("order_id") or "") == order_id
        and str(row.get("status") or "").strip().casefold() == "not issued"
        and row.get("due_date") is not None
        and row.get("invoice_id")
    ]
    follow_on: list[FinanceCrisisChange] = []
    for invoice in invoices:
        invoice_id = str(invoice["invoice_id"])
        target_key = f"invoice:{invoice_id}:due_date"
        follow_on.append(
            FinanceCrisisChange(
                change_id=f"{change.change_id}::{target_key}",
                planner_change_id=change.change_id,
                target_key=target_key,
                operation=operation,
                # A SET moves the delivery date to one exact day; the receipt has
                # to keep the billing gap observed in the baseline instead of
                # landing on that same day.
                value=(
                    value
                    if operation is not ChangeOperation.SET
                    else _shifted_receipt_date(order_due_date, invoice["due_date"], value)
                ),
                unit=unit,
                crisis_field=CrisisField.DEADLINE,
                source_text=change.source_text,
                parse_confidence=change.confidence,
            )
        )
    return follow_on


def _shifted_receipt_date(
    order_due_date: Any,
    invoice_due_date: Any,
    new_order_due_date: Any,
) -> str:
    """Keep the baseline billing gap when a delivery date is set to a fixed day."""

    baseline_order = _as_date(order_due_date, label="order due_date")
    baseline_invoice = _as_date(invoice_due_date, label="invoice due_date")
    target = _as_date(new_order_due_date, label="deadline target date")
    return (target + (baseline_invoice - baseline_order)).isoformat()


def _condition_operation(change: CrisisChange) -> ChangeOperation:
    if change.operation == "SET":
        return (
            ChangeOperation.REPLACE
            if change.unit == "TEXT"
            else ChangeOperation.SET
        )
    if change.operation == "INCREASE_BY":
        return (
            ChangeOperation.INCREASE_PERCENT
            if change.unit == "PERCENT"
            else ChangeOperation.ADD
        )
    if change.operation == "DECREASE_BY":
        return (
            ChangeOperation.DECREASE_PERCENT
            if change.unit == "PERCENT"
            else ChangeOperation.SUBTRACT
        )
    raise ValueError(
        f"{change.change_id} uses unsupported finance condition operation "
        f"{change.operation!r}"
    )


def _condition_change(change: CrisisChange) -> CrisisConditionChange:
    """Map a finance_condition_change onto a bank or credit-profile term.

    ``PERCENTAGE_POINTS`` is deliberately kept as an absolute move on a ratio
    stored in 0-1 form: "collateral ratio +5 percentage points" is 0.25 -> 0.30,
    never 0.25 * 1.05.
    """

    if change.target_field is None:
        raise ValueError(
            f"{change.change_id} requires target_field for a finance condition"
        )
    operation = _condition_operation(change)
    value: str | float
    if operation is ChangeOperation.REPLACE:
        if not isinstance(change.value, str) or not change.value.strip():
            raise ValueError(
                f"{change.change_id} text condition requires a text value"
            )
        value = change.value.strip()
    else:
        value = _number(change.value, change_id=change.change_id)
        if change.unit == "PERCENTAGE_POINTS":
            value = value / 100
    return CrisisConditionChange(
        change_id=f"{change.change_id}::{change.scope.casefold()}"
        f":{change.target_field}",
        planner_change_id=change.change_id,
        target="BANK_PRODUCT" if change.scope == "BANK_PRODUCT" else "CREDIT_PROFILE",
        target_record_ids=list(change.target_record_ids),
        target_field=change.target_field,
        operation=operation,
        value=value,
        unit=change.unit,
        source_text=change.source_text,
        parse_confidence=change.confidence,
    )


def build_planner_crisis_request(
    draft: CrisisDraft,
    *,
    baseline_session_id: int,
    baseline_hash: str,
    graph_id: str,
    scenario_id: str,
    finance_pack: FinanceBatchPack,
) -> CrisisBatchScenarioCreateRequest:
    """Resolve Planner categories into one atomic Finance Crisis batch."""

    contract_id = draft.output.contract_id
    if contract_id not in finance_pack.contract_ids:
        raise ValueError(
            "baseline_session_id does not contain the draft contract"
        )

    resolved: list[FinanceCrisisChange] = []
    conditions: list[CrisisConditionChange] = []
    for change in draft.output.changes:
        if change.category == "cost":
            resolved.extend(
                _cost_changes(
                    change,
                    contract_id=contract_id,
                    finance_pack=finance_pack,
                )
            )
        elif change.category == "payment":
            resolved.extend(
                _payment_changes(
                    change,
                    contract_id=contract_id,
                    finance_pack=finance_pack,
                )
            )
        elif change.category == "deadline":
            resolved.extend(
                _deadline_changes(
                    change,
                    contract_id=contract_id,
                    finance_pack=finance_pack,
                )
            )
        else:
            conditions.append(_condition_change(change))

    if not resolved and not conditions:
        raise ValueError("confirmed Planner draft has no supported changes")
    return CrisisBatchScenarioCreateRequest(
        scenario_id=scenario_id,
        baseline_session_id=baseline_session_id,
        graph_id=graph_id,
        changes=resolved,
        condition_changes=conditions,
        allow_stacked_cost_effects=(
            sum(
                item.crisis_field == CrisisField.COST
                for item in resolved
            )
            > 1
        ),
        draft_id=draft.output.draft_id,
        draft_version=draft.version,
        baseline_hash=baseline_hash,
    )


__all__ = ["build_planner_crisis_request"]
