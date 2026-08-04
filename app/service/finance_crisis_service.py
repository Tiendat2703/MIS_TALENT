"""Deterministic cost and payment-term scenarios for the Finance Agent.

This module is intentionally independent of database and Neo4j access.  A
caller first resolves a governed baseline and graph, then passes its
``baseline_inputs`` snapshot here.  ``finance_log`` remains an input adapter for
older direct callers; production Crisis orchestration reads the snapshot from
``public.context.finance_pack``.

Finance formulas remain owned by ``analyze_margin`` and ``analyze_liquidity``.
This service only applies a typed change, maps order-cost deltas onto monthly
cashflow, and prepares the baseline/after inputs for those calculators.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import math
import re
from typing import Any, Mapping

from app.schema.calculation_graph import ChangeOperation, CrisisField
from app.schema.finance_crisis import (
    CashflowChangeDetail,
    CashflowIncomeChangeDetail,
    CrisisCostAllocation,
    FinanceAppliedChangeResult,
    FinanceCalculationStep,
    FinanceCrisisBatchDeltas,
    FinanceCrisisBatchRequest,
    FinanceCrisisBatchResult,
    FinanceCrisisBatchSnapshot,
    FinanceCrisisChange,
    FinanceCrisisDeltas,
    FinanceCrisisRequest,
    FinanceCrisisResult,
    FinanceCrisisSnapshot,
    InvoiceDueDateRecalculation,
    MonthlyCostAllocation,
    PaymentTermsRecalculation,
)
from app.service.finance_handoff import resolve_funding_term_amount
from app.tools.FinanceAgent.liquidity import analyze_liquidity
from app.tools.FinanceAgent.margin import analyze_margin


_ORDER_COST_TARGET = re.compile(r"^order:([^:]+):estimated_cost$")
_CASHFLOW_COST_TARGET = re.compile(
    r"^cashflow:(\d{4}-(?:0[1-9]|1[0-2])):direct_cost$"
)
_CONTRACT_PAYMENT_TARGET = re.compile(r"^contract:([^:]+):payment_terms$")
_INVOICE_DUE_DATE_TARGET = re.compile(r"^invoice:([^:]+):due_date$")
_INVOICE_AMOUNT_TARGET = re.compile(r"^invoice:([^:]+):invoice_amount$")
_ORDER_DUE_DATE_TARGET = re.compile(r"^order:([^:]+):due_date$")
_CONTRACT_END_DATE_TARGET = re.compile(r"^contract:([^:]+):end_date$")
_DELIVERY_DATE_KINDS = {"ORDER_DUE_DATE", "CONTRACT_END_DATE"}
_PERCENT_UNITS = {"%", "PERCENT", "PERCENTAGE", "PCT"}
_DAY_UNITS = {"DAY", "DAYS"}
_TEXT_UNITS = {"TEXT"}
_CURRENCY_UNITS = {"VND"}


@dataclass(frozen=True)
class _ResolvedTarget:
    kind: str
    record_id: str
    field: str
    record_index: int
    before_value: Any


@dataclass(frozen=True)
class _PlannedBatchChange:
    """One validated, baseline-relative mutation in a Finance batch."""

    change: FinanceCrisisChange
    target: _ResolvedTarget
    changed_value: Any
    delta: float | None
    cost_by_month: dict[str, float]
    income_by_month: dict[str, float]
    allocation: CrisisCostAllocation | None
    payment_terms: PaymentTermsRecalculation | None
    invoice_due_date: InvoiceDueDateRecalculation | None


def _unit_key(unit: str | None) -> str | None:
    if unit is None:
        return None
    normalized = str(unit).strip().upper()
    if not normalized:
        return None
    return normalized


def _number(value: Any, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number")
    return result


def _iso_date(value: Any, *, label: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{label} must be an ISO date")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be an ISO date") from exc


def apply_change_value(
    current_value: Any,
    operation: ChangeOperation,
    value: Any,
    unit: str | None = None,
) -> Any:
    """Apply one operation with type/unit validation.

    This generic function also supports date and text operations needed by
    future Crisis branches.  The currently resolved Finance targets are numeric
    costs, so target-specific validation rejects ``SHIFT_DATE`` and ``REPLACE``
    before they can be used on those fields.
    """

    operation = ChangeOperation(operation)
    normalized_unit = _unit_key(unit)

    if operation is ChangeOperation.SHIFT_DATE:
        if normalized_unit not in (None, *_DAY_UNITS):
            raise ValueError("SHIFT_DATE unit must be DAY or DAYS")
        current_date = _iso_date(current_value, label="current_value")
        days = _number(value, label="SHIFT_DATE value")
        if not days.is_integer():
            raise ValueError("SHIFT_DATE value must be a whole number of days")
        shifted = current_date + timedelta(days=int(days))
        if isinstance(current_value, datetime):
            return datetime.combine(shifted, current_value.timetz())
        if isinstance(current_value, date):
            return shifted
        return shifted.isoformat()

    if operation is ChangeOperation.REPLACE:
        if normalized_unit not in (None, *_TEXT_UNITS):
            raise ValueError("REPLACE unit must be TEXT")
        if not isinstance(current_value, str) or not isinstance(value, str):
            raise ValueError("REPLACE requires text current_value and value")
        return value

    current = _number(current_value, label="current_value")
    operand = _number(value, label=f"{operation.value} value")

    if operation in {
        ChangeOperation.INCREASE_PERCENT,
        ChangeOperation.DECREASE_PERCENT,
    }:
        if normalized_unit not in (None, *_PERCENT_UNITS):
            raise ValueError(
                f"{operation.value} unit must be PERCENT, PCT, or %"
            )
        if operand < 0:
            raise ValueError(f"{operation.value} value cannot be negative")
        if operation is ChangeOperation.DECREASE_PERCENT and operand > 100:
            raise ValueError("DECREASE_PERCENT value cannot exceed 100")
        direction = 1.0 if operation is ChangeOperation.INCREASE_PERCENT else -1.0
        return round(current * (1.0 + direction * operand / 100.0), 2)

    if normalized_unit not in (None, *_CURRENCY_UNITS):
        raise ValueError(f"{operation.value} unit must be VND for a cost target")

    if operation is ChangeOperation.SET:
        return round(operand, 2)
    if operation is ChangeOperation.ADD:
        return round(current + operand, 2)
    if operation is ChangeOperation.SUBTRACT:
        return round(current - operand, 2)

    raise ValueError(f"Unsupported change operation: {operation.value}")


def _baseline_from_sources(
    request: FinanceCrisisRequest | FinanceCrisisBatchRequest,
    *,
    finance_log: Mapping[str, Any] | None,
    baseline_inputs: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if (finance_log is None) == (baseline_inputs is None):
        raise ValueError(
            "Provide exactly one of finance_log or baseline_inputs"
        )

    if finance_log is not None:
        log_session = finance_log.get("session_id")
        if (
            log_session is not None
            and int(log_session) != request.baseline_session_id
        ):
            raise ValueError(
                "FinanceLogs session_id does not match baseline_session_id"
            )
        raw = finance_log.get("baseline_inputs")
        if raw is None and isinstance(finance_log.get("response"), Mapping):
            raw = finance_log["response"].get("baseline_inputs")
        if raw is None:
            raise ValueError("FinanceLogs does not contain baseline_inputs")
    else:
        raw = baseline_inputs

    if not isinstance(raw, Mapping):
        raise ValueError("baseline_inputs must be an object")
    return deepcopy(dict(raw))


def _record_list(inputs: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    records = inputs.get(key)
    if not isinstance(records, list):
        raise ValueError(f"baseline_inputs.{key} must be a list")
    if not all(isinstance(record, dict) for record in records):
        raise ValueError(f"baseline_inputs.{key} must contain objects")
    return records


def _validated_month(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-(?:0[1-9]|1[0-2])", value
    ):
        raise ValueError(f"{label} must use YYYY-MM")
    return value


def _unique_record(
    records: list[dict[str, Any]],
    *,
    id_field: str,
    record_id: str,
    collection: str,
) -> tuple[int, dict[str, Any]]:
    found = [
        (index, record)
        for index, record in enumerate(records)
        if str(record.get(id_field)) == record_id
    ]
    if not found:
        raise ValueError(
            f"Target record {record_id!r} does not exist in baseline_inputs.{collection}"
        )
    if len(found) > 1:
        raise ValueError(
            f"Target record {record_id!r} is duplicated in baseline_inputs.{collection}"
        )
    return found[0]


_PAID_INVOICE_STATUSES = {"paid", "settled", "cancelled", "canceled"}


def _invoice_is_unpaid(invoice: Mapping[str, Any]) -> bool:
    """Return whether an invoice can still move forecast cash-in."""

    return (
        invoice.get("paid_date") is None
        and str(invoice.get("status") or "").strip().casefold()
        not in _PAID_INVOICE_STATUSES
    )


def _resolve_target(
    inputs: Mapping[str, Any],
    target_key: str,
) -> _ResolvedTarget:
    order_match = _ORDER_COST_TARGET.fullmatch(target_key)
    if order_match:
        order_id = order_match.group(1)
        orders = _record_list(inputs, "orders")
        index, order = _unique_record(
            orders,
            id_field="order_id",
            record_id=order_id,
            collection="orders",
        )
        if order.get("estimated_cost") is None:
            raise ValueError(f"Order {order_id!r} has no estimated_cost baseline")
        before = _number(
            order["estimated_cost"],
            label=f"orders[{order_id}].estimated_cost",
        )
        return _ResolvedTarget(
            kind="ORDER_ESTIMATED_COST",
            record_id=order_id,
            field="estimated_cost",
            record_index=index,
            before_value=before,
        )

    cashflow_match = _CASHFLOW_COST_TARGET.fullmatch(target_key)
    if cashflow_match:
        month = cashflow_match.group(1)
        cashflow = _record_list(inputs, "cashflow")
        index, row = _unique_record(
            cashflow,
            id_field="month",
            record_id=month,
            collection="cashflow",
        )
        if row.get("direct_cost") is None:
            raise ValueError(f"Cashflow month {month!r} has no direct_cost baseline")
        before = _number(
            row["direct_cost"],
            label=f"cashflow[{month}].direct_cost",
        )
        return _ResolvedTarget(
            kind="CASHFLOW_DIRECT_COST",
            record_id=month,
            field="direct_cost",
            record_index=index,
            before_value=before,
        )

    invoice_match = _INVOICE_DUE_DATE_TARGET.fullmatch(target_key)
    if invoice_match:
        invoice_id = invoice_match.group(1)
        invoices = _record_list(inputs, "invoices")
        index, invoice = _unique_record(
            invoices,
            id_field="invoice_id",
            record_id=invoice_id,
            collection="invoices",
        )
        if not _invoice_is_unpaid(invoice):
            raise ValueError(
                f"Invoice {invoice_id!r} is already paid or closed"
            )
        before = _iso_date(
            invoice.get("due_date"),
            label=f"invoices[{invoice_id}].due_date",
        ).isoformat()
        invoice_amount = _number(
            invoice.get("invoice_amount"),
            label=f"invoices[{invoice_id}].invoice_amount",
        )
        if invoice_amount < 0:
            raise ValueError(
                f"Invoice {invoice_id!r} has a negative invoice_amount"
            )
        return _ResolvedTarget(
            kind="INVOICE_DUE_DATE",
            record_id=invoice_id,
            field="due_date",
            record_index=index,
            before_value=before,
        )

    invoice_amount_match = _INVOICE_AMOUNT_TARGET.fullmatch(target_key)
    if invoice_amount_match:
        invoice_id = invoice_amount_match.group(1)
        invoices = _record_list(inputs, "invoices")
        index, invoice = _unique_record(
            invoices,
            id_field="invoice_id",
            record_id=invoice_id,
            collection="invoices",
        )
        if not _invoice_is_unpaid(invoice):
            raise ValueError(
                f"Invoice {invoice_id!r} is already paid or closed"
            )
        before_amount = _number(
            invoice.get("invoice_amount"),
            label=f"invoices[{invoice_id}].invoice_amount",
        )
        if before_amount <= 0:
            raise ValueError(
                f"Invoice {invoice_id!r} has no positive invoice_amount to collect"
            )
        return _ResolvedTarget(
            kind="INVOICE_AMOUNT",
            record_id=invoice_id,
            field="invoice_amount",
            record_index=index,
            before_value=before_amount,
        )

    order_due_match = _ORDER_DUE_DATE_TARGET.fullmatch(target_key)
    if order_due_match:
        order_id = order_due_match.group(1)
        orders = _record_list(inputs, "orders")
        index, order = _unique_record(
            orders,
            id_field="order_id",
            record_id=order_id,
            collection="orders",
        )
        before = _iso_date(
            order.get("due_date"),
            label=f"orders[{order_id}].due_date",
        ).isoformat()
        return _ResolvedTarget(
            kind="ORDER_DUE_DATE",
            record_id=order_id,
            field="due_date",
            record_index=index,
            before_value=before,
        )

    contract_end_match = _CONTRACT_END_DATE_TARGET.fullmatch(target_key)
    if contract_end_match:
        contract_id = contract_end_match.group(1)
        contracts = _record_list(inputs, "contracts")
        index, contract = _unique_record(
            contracts,
            id_field="contract_id",
            record_id=contract_id,
            collection="contracts",
        )
        before = _iso_date(
            contract.get("end_date"),
            label=f"contracts[{contract_id}].end_date",
        ).isoformat()
        return _ResolvedTarget(
            kind="CONTRACT_END_DATE",
            record_id=contract_id,
            field="end_date",
            record_index=index,
            before_value=before,
        )

    payment_match = _CONTRACT_PAYMENT_TARGET.fullmatch(target_key)
    if payment_match:
        contract_id = payment_match.group(1)
        contracts = _record_list(inputs, "contracts")
        index, contract = _unique_record(
            contracts,
            id_field="contract_id",
            record_id=contract_id,
            collection="contracts",
        )
        raw_terms = contract.get("payment_terms")
        if not isinstance(raw_terms, str) or not raw_terms.strip():
            raise ValueError(
                f"Contract {contract_id!r} has no payment_terms baseline"
            )
        return _ResolvedTarget(
            kind="CONTRACT_PAYMENT_TERMS",
            record_id=contract_id,
            field="payment_terms",
            record_index=index,
            before_value=raw_terms,
        )

    raise ValueError(
        "Unsupported target_key. Expected order:{id}:estimated_cost or "
        "cashflow:{YYYY-MM}:direct_cost or "
        "invoice:{id}:due_date or invoice:{id}:invoice_amount or "
        "contract:{id}:payment_terms or "
        "order:{id}:due_date or contract:{id}:end_date"
    )


def _validate_finance_cost_change(change: FinanceCrisisChange) -> float:
    if change.crisis_field is not CrisisField.COST:
        raise ValueError(
            "Finance cost scenario requires crisis_field=cost_change"
        )
    operation = change.operation
    if operation in {ChangeOperation.SHIFT_DATE, ChangeOperation.REPLACE}:
        raise ValueError(f"{operation.value} cannot be applied to a cost target")
    result = apply_change_value(
        current_value=0.0,  # validates operation, value, and unit semantics
        operation=operation,
        value=change.value,
        unit=change.unit,
    )
    return _number(result, label="validated change result")


def _validate_finance_payment_change(change: FinanceCrisisChange) -> str:
    if change.crisis_field is not CrisisField.PAYMENT:
        raise ValueError(
            "Finance payment scenario requires crisis_field=payment_change"
        )
    if change.operation is not ChangeOperation.REPLACE:
        raise ValueError(
            "Contract payment_terms only supports operation=REPLACE"
        )
    if not isinstance(change.value, str) or not change.value.strip():
        raise ValueError("payment_terms replacement value must be non-empty text")
    normalized_unit = _unit_key(change.unit)
    if normalized_unit not in (None, *_TEXT_UNITS):
        raise ValueError("payment_terms replacement unit must be TEXT")
    return change.value.strip()


def _validate_invoice_due_date_change(
    change: FinanceCrisisChange,
    target: _ResolvedTarget,
) -> str:
    # A payment card moves a receipt directly. A deadline card moves it through
    # the order it bills: 07_INVOICES links the two by order_id, so billing a
    # later delivery later is derived evidence, not a second announced fact. The
    # crisis_field stays DEADLINE so the audit trail names the card that caused it.
    if change.crisis_field not in {CrisisField.PAYMENT, CrisisField.DEADLINE}:
        raise ValueError(
            "Invoice due-date scenario requires crisis_field=payment_change "
            "or a deadline_change that governs the invoiced order"
        )
    normalized_unit = _unit_key(change.unit)
    if change.operation is ChangeOperation.SHIFT_DATE:
        if normalized_unit not in (None, *_DAY_UNITS):
            raise ValueError("Invoice due-date shift unit must be DAY or DAYS")
        return str(
            apply_change_value(
                target.before_value,
                change.operation,
                change.value,
                change.unit,
            )
        )
    if change.operation is ChangeOperation.SET:
        if normalized_unit != "DATE":
            raise ValueError("Invoice due-date SET unit must be DATE")
        return _iso_date(
            change.value,
            label="invoice due-date SET value",
        ).isoformat()
    raise ValueError(
        "Invoice due-date only supports operation=SHIFT_DATE or SET"
    )


def _invoice_due_date_recalculation(
    inputs: Mapping[str, Any],
    target: _ResolvedTarget,
    after_due_date: str,
    *,
    cashflow_months: set[str],
    amount_override: float | None = None,
) -> InvoiceDueDateRecalculation:
    """Move a forecast receipt to a new month.

    ``amount_override`` is the collected figure when the same batch also says
    the customer pays short: only that much travels to the new month.
    """
    invoice = _record_list(inputs, "invoices")[target.record_index]
    before_due_date = _iso_date(
        target.before_value,
        label=f"invoices[{target.record_id}].due_date",
    ).isoformat()
    normalized_after = _iso_date(
        after_due_date,
        label="invoice due-date after value",
    ).isoformat()
    invoice_amount = (
        amount_override
        if amount_override is not None
        else _number(
            invoice.get("invoice_amount"),
            label=f"invoices[{target.record_id}].invoice_amount",
        )
    )
    old_month = before_due_date[:7]
    new_month = normalized_after[:7]
    return InvoiceDueDateRecalculation(
        invoice_id=target.record_id,
        before_due_date=before_due_date,
        after_due_date=normalized_after,
        invoice_amount=invoice_amount,
        old_month=old_month,
        new_month=new_month,
        old_month_in_horizon=old_month in cashflow_months,
        new_month_in_horizon=new_month in cashflow_months,
    )


def _validate_delivery_date_change(
    change: FinanceCrisisChange,
    target: _ResolvedTarget,
) -> str:
    """Validate a ``deadline_change`` on an order or contract delivery date."""

    if change.crisis_field is not CrisisField.DEADLINE:
        raise ValueError(
            f"{target.field} scenario requires crisis_field=deadline_change"
        )
    normalized_unit = _unit_key(change.unit)
    if change.operation is ChangeOperation.SHIFT_DATE:
        if normalized_unit not in (None, *_DAY_UNITS):
            raise ValueError(
                f"{target.field} shift unit must be DAY or DAYS"
            )
        return str(
            apply_change_value(
                target.before_value,
                change.operation,
                change.value,
                change.unit,
            )
        )
    if change.operation is ChangeOperation.SET:
        if normalized_unit != "DATE":
            raise ValueError(f"{target.field} SET unit must be DATE")
        return _iso_date(
            change.value,
            label=f"{target.field} SET value",
        ).isoformat()
    raise ValueError(
        f"{target.field} only supports operation=SHIFT_DATE or SET"
    )


def _validate_change_for_target(
    change: FinanceCrisisChange,
    target: _ResolvedTarget,
) -> Any:
    if target.kind == "CONTRACT_PAYMENT_TERMS":
        return _validate_finance_payment_change(change)
    if target.kind == "INVOICE_DUE_DATE":
        return _validate_invoice_due_date_change(change, target)
    if target.kind == "INVOICE_AMOUNT":
        return _validate_invoice_amount_change(change, target)
    if target.kind in _DELIVERY_DATE_KINDS:
        return _validate_delivery_date_change(change, target)
    return _validate_finance_cost_change(change)


def _validate_invoice_amount_change(
    change: FinanceCrisisChange,
    target: _ResolvedTarget,
) -> float:
    """Validate a short collection announced against an open invoice.

    ``payment_change`` covers a customer paying late; it also covers a customer
    paying only part of what is due. 07_INVOICES holds one row per order with
    the whole amount, so the shortfall is expressed on that amount rather than
    by inventing instalment rows the workbook does not have.
    """

    if change.crisis_field is not CrisisField.PAYMENT:
        raise ValueError(
            "An invoice amount target requires crisis_field=payment_change"
        )
    if change.operation in {ChangeOperation.SHIFT_DATE, ChangeOperation.REPLACE}:
        raise ValueError(
            f"{change.operation.value} cannot be applied to an invoice amount"
        )
    collected = _number(
        apply_change_value(
            target.before_value,
            change.operation,
            change.value,
            change.unit,
        ),
        label=f"{change.target_key} after change",
    )
    if collected < 0:
        raise ValueError("collected invoice amount cannot be negative")
    if collected > target.before_value:
        raise ValueError(
            "an invoice cannot collect more than its invoiced amount; "
            f"{target.record_id} is invoiced at {target.before_value}"
        )
    if collected == target.before_value:
        raise ValueError(
            f"{change.change_id} does not change invoice {target.record_id}"
        )
    return collected


def _month_range(start: Any, end: Any) -> list[str]:
    start_date = _iso_date(start, label="order_date")
    end_date = _iso_date(end, label="due_date")
    if end_date < start_date:
        raise ValueError("due_date cannot be before order_date")

    result: list[str] = []
    year, month = start_date.year, start_date.month
    while (year, month) <= (end_date.year, end_date.month):
        result.append(f"{year:04d}-{month:02d}")
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return result


def _split_evenly(total: float, months: list[str]) -> dict[str, float]:
    if not months:
        raise ValueError("At least one allocation month is required")
    total = round(total, 2)
    ordinary = round(total / len(months), 2)
    result = {month: ordinary for month in months[:-1]}
    result[months[-1]] = round(total - ordinary * (len(months) - 1), 2)
    return result


def _normalize_cashflow(
    inputs: Mapping[str, Any],
) -> list[dict[str, Any]]:
    cashflow = _record_list(inputs, "cashflow")
    seen: set[str] = set()
    for row in cashflow:
        month = _validated_month(row.get("month"), label="cashflow.month")
        if month in seen:
            raise ValueError(f"Cashflow month {month!r} is duplicated")
        seen.add(month)
        for field in (
            "direct_cost",
            "expected_cash_in",
            "expected_cash_out",
            "cash_reserve_minimum",
            "projected_closing_cash",
        ):
            if row.get(field) is None:
                raise ValueError(f"Cashflow month {month!r} has no {field}")
            _number(row[field], label=f"cashflow[{month}].{field}")
    return sorted(cashflow, key=lambda row: row["month"])


def _payment_terms_recalculation(
    inputs: Mapping[str, Any],
    target: _ResolvedTarget,
    after_terms: str,
) -> PaymentTermsRecalculation:
    """Map payment-method text without changing aggregate monthly cashflow."""

    contracts = _record_list(inputs, "contracts")
    contract = contracts[target.record_index]
    before_terms = str(target.before_value)
    raw_contract_value = contract.get("contract_value")
    contract_value: float | None = None
    if raw_contract_value is not None:
        try:
            parsed_value = _number(
                raw_contract_value,
                label=f"contracts[{target.record_id}].contract_value",
            )
        except ValueError:
            parsed_value = 0.0
        if parsed_value > 0:
            contract_value = parsed_value

    return PaymentTermsRecalculation(
        contract_id=target.record_id,
        before_terms=before_terms,
        after_terms=after_terms,
        funding_term_before=resolve_funding_term_amount(
            before_terms,
            contract_value,
        ),
        funding_term_after=resolve_funding_term_amount(
            after_terms,
            contract_value,
        ),
    )


def _overlay_cost_deltas(
    inputs: dict[str, Any],
    cost_by_month: Mapping[str, float],
) -> list[CashflowChangeDetail]:
    cashflow = _normalize_cashflow(inputs)
    inputs["cashflow"] = cashflow

    normalized_deltas: dict[str, float] = {}
    for month, delta in cost_by_month.items():
        normalized_month = _validated_month(month, label="cost delta month")
        normalized_deltas[normalized_month] = round(
            _number(delta, label=f"cost delta for {normalized_month}"),
            2,
        )

    delta_months = sorted(normalized_deltas)
    next_delta = 0
    cumulative = 0.0
    details: list[CashflowChangeDetail] = []

    for row in cashflow:
        month = row["month"]
        while next_delta < len(delta_months) and delta_months[next_delta] <= month:
            cumulative = round(
                cumulative + normalized_deltas[delta_months[next_delta]],
                2,
            )
            next_delta += 1

        exact_delta = normalized_deltas.get(month, 0.0)
        direct_before = _number(
            row["direct_cost"], label=f"cashflow[{month}].direct_cost"
        )
        out_before = _number(
            row["expected_cash_out"],
            label=f"cashflow[{month}].expected_cash_out",
        )
        closing_before = _number(
            row["projected_closing_cash"],
            label=f"cashflow[{month}].projected_closing_cash",
        )

        direct_after = round(direct_before + exact_delta, 2)
        out_after = round(out_before + exact_delta, 2)
        closing_after = round(closing_before - cumulative, 2)
        if direct_after < 0 or out_after < 0:
            raise ValueError(
                f"Cost change would make cashflow values negative in {month}"
            )

        row["direct_cost"] = direct_after
        row["expected_cash_out"] = out_after
        row["projected_closing_cash"] = closing_after
        details.append(
            CashflowChangeDetail(
                month=month,
                cost_delta=exact_delta,
                cumulative_cost_delta=cumulative,
                direct_cost_before=direct_before,
                direct_cost_after=direct_after,
                expected_cash_out_before=out_before,
                expected_cash_out_after=out_after,
                projected_closing_cash_before=closing_before,
                projected_closing_cash_after=closing_after,
            )
        )

    return details


def _invoice_income_deltas(
    recalculation: InvoiceDueDateRecalculation,
) -> dict[str, float]:
    """Move a forecast receipt from the old due month to the new one."""

    if recalculation.old_month == recalculation.new_month:
        return {}
    return {
        recalculation.old_month: -recalculation.invoice_amount,
        recalculation.new_month: recalculation.invoice_amount,
    }


def _overlay_invoice_income_deltas(
    inputs: dict[str, Any],
    income_by_month: Mapping[str, float],
) -> list[CashflowIncomeChangeDetail]:
    """Apply invoice receipt movements and carry them through closing cash."""

    cashflow = _normalize_cashflow(inputs)
    inputs["cashflow"] = cashflow

    normalized_deltas: dict[str, float] = {}
    for month, delta in income_by_month.items():
        normalized_month = _validated_month(
            month,
            label="invoice income delta month",
        )
        normalized_deltas[normalized_month] = round(
            normalized_deltas.get(normalized_month, 0.0)
            + _number(delta, label=f"invoice income delta for {normalized_month}"),
            2,
        )

    delta_months = sorted(normalized_deltas)
    next_delta = 0
    cumulative = 0.0
    details: list[CashflowIncomeChangeDetail] = []
    for row in cashflow:
        month = row["month"]
        while next_delta < len(delta_months) and delta_months[next_delta] <= month:
            cumulative = round(
                cumulative + normalized_deltas[delta_months[next_delta]],
                2,
            )
            next_delta += 1

        exact_delta = normalized_deltas.get(month, 0.0)
        expected_in_before = _number(
            row["expected_cash_in"],
            label=f"cashflow[{month}].expected_cash_in",
        )
        closing_before = _number(
            row["projected_closing_cash"],
            label=f"cashflow[{month}].projected_closing_cash",
        )
        expected_in_after = round(expected_in_before + exact_delta, 2)
        if expected_in_after < 0:
            raise ValueError(
                "Invoice due-date change would make expected_cash_in "
                f"negative in {month}"
            )
        closing_after = round(closing_before + cumulative, 2)
        row["expected_cash_in"] = expected_in_after
        row["projected_closing_cash"] = closing_after
        details.append(
            CashflowIncomeChangeDetail(
                month=month,
                expected_cash_in_delta=exact_delta,
                cumulative_expected_cash_in_delta=cumulative,
                expected_cash_in_before=expected_in_before,
                expected_cash_in_after=expected_in_after,
                projected_closing_cash_before=closing_before,
                projected_closing_cash_after=closing_after,
            )
        )
    return details


def _margin_delta(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    order_id: str,
) -> dict[str, float]:
    def order_metric(payload: Mapping[str, Any], field: str) -> float:
        rows = [
            row
            for row in payload.get("by_order", [])
            if str(row.get("order_id")) == order_id
        ]
        if len(rows) != 1:
            raise ValueError(
                f"Margin calculator did not return exactly one order {order_id!r}"
            )
        return _number(rows[0].get(field), label=f"margin.by_order.{field}")

    fields = (
        "portfolio_cost",
        "portfolio_margin_amount",
        "portfolio_margin_pct",
    )
    result = {
        field: round(
            _number(after.get(field), label=f"margin.after.{field}")
            - _number(before.get(field), label=f"margin.before.{field}"),
            4 if field.endswith("_pct") else 2,
        )
        for field in fields
    }
    result["order_margin_amount"] = round(
        order_metric(after, "margin_amount")
        - order_metric(before, "margin_amount"),
        2,
    )
    result["order_margin_pct"] = round(
        order_metric(after, "margin_pct")
        - order_metric(before, "margin_pct"),
        4,
    )
    return result


def _dump(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _append_calculation_step(
    steps: list[FinanceCalculationStep],
    *,
    stage: str,
    component: str,
    inputs: Mapping[str, Any] | None = None,
    outputs: Mapping[str, Any] | None = None,
) -> None:
    steps.append(
        FinanceCalculationStep(
            sequence=len(steps) + 1,
            stage=stage,
            component=component,
            inputs=deepcopy(dict(inputs or {})),
            outputs=deepcopy(dict(outputs or {})),
        )
    )


def _summary(
    payload: Mapping[str, Any],
    fields: tuple[str, ...],
) -> dict[str, Any]:
    return {
        field: deepcopy(payload[field])
        for field in fields
        if field in payload
    }


def _cashflow_trace(
    details: list[CashflowChangeDetail],
) -> list[dict[str, Any]]:
    return [
        detail.model_dump(mode="json")
        for detail in details
        if detail.cost_delta != 0 or detail.cumulative_cost_delta != 0
    ]


def _income_cashflow_trace(
    details: list[CashflowIncomeChangeDetail],
) -> list[dict[str, Any]]:
    return [
        detail.model_dump(mode="json")
        for detail in details
        if (
            detail.expected_cash_in_delta != 0
            or detail.cumulative_expected_cash_in_delta != 0
        )
    ]


def _batch_margin_delta(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    order_ids: list[str],
) -> dict[str, float]:
    """Return aggregate and per-order margin movement for one batch."""

    result = {
        field: round(
            _number(after.get(field), label=f"margin.after.{field}")
            - _number(before.get(field), label=f"margin.before.{field}"),
            4 if field.endswith("_pct") else 2,
        )
        for field in (
            "portfolio_cost",
            "portfolio_margin_amount",
            "portfolio_margin_pct",
        )
    }

    def order_metric(
        payload: Mapping[str, Any],
        order_id: str,
        field: str,
    ) -> float:
        matches = [
            row
            for row in payload.get("by_order", [])
            if str(row.get("order_id")) == order_id
        ]
        if len(matches) != 1:
            raise ValueError(
                "Margin calculator did not return exactly one order "
                f"{order_id!r}"
            )
        return _number(
            matches[0].get(field),
            label=f"margin.by_order[{order_id}].{field}",
        )

    for order_id in order_ids:
        result[f"order:{order_id}:margin_amount"] = round(
            order_metric(after, order_id, "margin_amount")
            - order_metric(before, order_id, "margin_amount"),
            2,
        )
        result[f"order:{order_id}:margin_pct"] = round(
            order_metric(after, order_id, "margin_pct")
            - order_metric(before, order_id, "margin_pct"),
            4,
        )
    return result


def _plan_batch_changes(
    request: FinanceCrisisBatchRequest,
    scenario_inputs: dict[str, Any],
    *,
    cashflow_months: set[str],
) -> list[_PlannedBatchChange]:
    """Validate every change and calculate baseline-relative deltas.

    No baseline record is mutated here. This makes validation atomic and keeps
    the final outcome independent from the order of ``request.changes``.
    """

    # A cost delta is spread between an order's start and due month. When the
    # same batch also moves that due date, the allocation must follow the
    # scenario schedule instead of the baseline one.
    scenario_order_due_dates: dict[str, str] = {}
    for change in request.changes:
        if _ORDER_DUE_DATE_TARGET.fullmatch(change.target_key) is None:
            continue
        due_target = _resolve_target(scenario_inputs, change.target_key)
        scenario_order_due_dates[due_target.record_id] = (
            _validate_delivery_date_change(change, due_target)
        )

    # The same reasoning for a receipt: when a batch says the customer pays
    # short *and* pays late, the amount that moves months is the reduced one.
    # Reading the invoiced figure for the date move would take the shortfall out
    # of the old month and carry the full amount to the new one, so the receipt
    # is counted twice.
    scenario_invoice_amounts: dict[str, float] = {}
    for change in request.changes:
        if _INVOICE_AMOUNT_TARGET.fullmatch(change.target_key) is None:
            continue
        amount_target = _resolve_target(scenario_inputs, change.target_key)
        scenario_invoice_amounts[amount_target.record_id] = (
            _validate_invoice_amount_change(change, amount_target)
        )

    planned: list[_PlannedBatchChange] = []
    for change in request.changes:
        target = _resolve_target(scenario_inputs, change.target_key)
        validated_value = _validate_change_for_target(change, target)

        if target.kind == "CONTRACT_PAYMENT_TERMS":
            changed_value = str(
                apply_change_value(
                    target.before_value,
                    change.operation,
                    validated_value,
                    change.unit,
                )
            )
            payment_terms = _payment_terms_recalculation(
                scenario_inputs,
                target,
                changed_value,
            )
            planned.append(
                _PlannedBatchChange(
                    change=change,
                    target=target,
                    changed_value=changed_value,
                    delta=None,
                    cost_by_month={},
                    income_by_month={},
                    allocation=None,
                    payment_terms=payment_terms,
                    invoice_due_date=None,
                )
            )
            continue

        if target.kind in _DELIVERY_DATE_KINDS:
            # A moved delivery date is Risk & Compliance evidence: it changes
            # penalty exposure and approval conditions, not the amount or the
            # month of any cash movement already booked in the snapshot.
            planned.append(
                _PlannedBatchChange(
                    change=change,
                    target=target,
                    changed_value=str(validated_value),
                    delta=None,
                    cost_by_month={},
                    income_by_month={},
                    allocation=None,
                    payment_terms=None,
                    invoice_due_date=None,
                )
            )
            continue

        if target.kind == "INVOICE_DUE_DATE":
            changed_value = str(validated_value)
            invoice_due_date = _invoice_due_date_recalculation(
                scenario_inputs,
                target,
                changed_value,
                cashflow_months=cashflow_months,
                amount_override=scenario_invoice_amounts.get(target.record_id),
            )
            planned.append(
                _PlannedBatchChange(
                    change=change,
                    target=target,
                    changed_value=changed_value,
                    delta=None,
                    cost_by_month={},
                    income_by_month=_invoice_income_deltas(invoice_due_date),
                    allocation=None,
                    payment_terms=None,
                    invoice_due_date=invoice_due_date,
                )
            )
            continue

        if target.kind == "INVOICE_AMOUNT":
            invoice = _record_list(scenario_inputs, "invoices")[
                target.record_index
            ]
            due_month = _iso_date(
                invoice.get("due_date"),
                label=f"invoices[{target.record_id}].due_date",
            ).isoformat()[:7]
            shortfall = round(validated_value - target.before_value, 2)
            planned.append(
                _PlannedBatchChange(
                    change=change,
                    target=target,
                    changed_value=validated_value,
                    delta=shortfall,
                    cost_by_month={},
                    # The uncollected part leaves the month it was forecast in.
                    # It is not re-booked anywhere: the Crisis Card says the
                    # customer paid short, not when the rest arrives, and
                    # placing it in a later month would invent a date.
                    income_by_month={due_month: shortfall},
                    allocation=None,
                    payment_terms=None,
                    invoice_due_date=None,
                )
            )
            continue

        changed_value = _number(
            apply_change_value(
                target.before_value,
                change.operation,
                change.value,
                change.unit,
            ),
            label=f"{change.target_key} after change",
        )
        if changed_value < 0:
            raise ValueError(f"{target.field} cannot be negative")
        delta = round(changed_value - target.before_value, 2)

        allocation: CrisisCostAllocation | None = None
        cost_by_month: dict[str, float]
        if target.kind == "ORDER_ESTIMATED_COST":
            order = _record_list(
                scenario_inputs,
                "orders",
            )[target.record_index]
            active_months = _month_range(
                order.get("order_date"),
                scenario_order_due_dates.get(
                    target.record_id,
                    order.get("due_date"),
                ),
            )
            cost_by_month = _split_evenly(delta, active_months)
            in_horizon = round(
                sum(
                    month_delta
                    for month, month_delta in cost_by_month.items()
                    if month in cashflow_months
                ),
                2,
            )
            allocation = CrisisCostAllocation(
                policy="EVEN_BETWEEN_ORDER_AND_DUE_MONTH",
                order_id=target.record_id,
                start_month=active_months[0],
                end_month=active_months[-1],
                months=[
                    MonthlyCostAllocation(
                        month=month,
                        delta=month_delta,
                        in_cashflow_horizon=month in cashflow_months,
                    )
                    for month, month_delta in cost_by_month.items()
                ],
                in_horizon_delta=in_horizon,
                out_of_horizon_delta=round(delta - in_horizon, 2),
            )
        else:
            cost_by_month = {target.record_id: delta}

        planned.append(
            _PlannedBatchChange(
                change=change,
                target=target,
                changed_value=changed_value,
                delta=delta,
                cost_by_month=cost_by_month,
                income_by_month={},
                allocation=allocation,
                payment_terms=None,
                invoice_due_date=None,
            )
        )
    return planned


def _sum_cost_deltas(
    planned: list[_PlannedBatchChange],
) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    derived: dict[str, float] = {}
    explicit: dict[str, float] = {}
    for item in planned:
        if item.target.kind == "ORDER_ESTIMATED_COST":
            destination = derived
        elif item.target.kind == "CASHFLOW_DIRECT_COST":
            destination = explicit
        else:
            continue
        for month, delta in item.cost_by_month.items():
            destination[month] = round(
                destination.get(month, 0.0) + delta,
                2,
            )

    combined = dict(derived)
    for month, delta in explicit.items():
        combined[month] = round(combined.get(month, 0.0) + delta, 2)
    return derived, explicit, combined


_INVOICE_INCOME_KINDS = {"INVOICE_DUE_DATE", "INVOICE_AMOUNT"}


def _sum_invoice_income_deltas(
    planned: list[_PlannedBatchChange],
) -> dict[str, float]:
    """Combine every forecast receipt movement the batch produced.

    A moved due date shifts an amount between two months; a short collection
    removes part of one. Both land on ``expected_cash_in``, so they add up in
    the same place and a card carrying both nets out correctly.
    """
    combined: dict[str, float] = {}
    for item in planned:
        if item.target.kind not in _INVOICE_INCOME_KINDS:
            continue
        for month, delta in item.income_by_month.items():
            combined[month] = round(combined.get(month, 0.0) + delta, 2)
    return combined
def recalculate_finance_crisis(
    request: FinanceCrisisRequest | Mapping[str, Any],
    *,
    finance_log: Mapping[str, Any] | None = None,
    baseline_inputs: Mapping[str, Any] | None = None,
) -> FinanceCrisisResult:
    """Run one immutable Finance cost scenario.

    Production callers pass ``baseline_inputs`` from the authoritative context
    pack. ``finance_log`` may keep it at the root or inside ``response`` only
    for compatibility with historical callers and fixtures.
    """

    if not isinstance(request, FinanceCrisisRequest):
        request = FinanceCrisisRequest.model_validate(request)

    calculation_trace: list[FinanceCalculationStep] = []
    scenario_inputs = _baseline_from_sources(
        request,
        finance_log=finance_log,
        baseline_inputs=baseline_inputs,
    )
    target = _resolve_target(scenario_inputs, request.change.target_key)
    validated_change_value = _validate_change_for_target(
        request.change,
        target,
    )
    _append_calculation_step(
        calculation_trace,
        stage="RESOLVE_TARGET",
        component=(
            "app.service.finance_crisis_service._resolve_target"
        ),
        inputs={"target_key": request.change.target_key},
        outputs={
            "target_kind": target.kind,
            "record_id": target.record_id,
            "field": target.field,
            "before_value": target.before_value,
        },
    )

    cashflow_before = deepcopy(_normalize_cashflow(scenario_inputs))
    profile = scenario_inputs.get("profile")
    if profile is not None and not isinstance(profile, dict):
        raise ValueError("baseline_inputs.profile must be an object")

    margin_before_payload: dict[str, Any] | None = None
    margin_after_payload: dict[str, Any] | None = None
    allocation: CrisisCostAllocation | None = None
    payment_terms_result: PaymentTermsRecalculation | None = None
    invoice_due_date_result: InvoiceDueDateRecalculation | None = None
    requires_confirmation = False
    income_details: list[CashflowIncomeChangeDetail] = []

    if target.kind == "CONTRACT_PAYMENT_TERMS":
        after_value = str(
            apply_change_value(
                target.before_value,
                request.change.operation,
                validated_change_value,
                request.change.unit,
            )
        )
        payment_terms_result = _payment_terms_recalculation(
            scenario_inputs,
            target,
            after_value,
        )
        requires_confirmation = payment_terms_result.requires_confirmation
        contracts = _record_list(scenario_inputs, "contracts")
        contracts[target.record_index][target.field] = after_value
        target_delta = None
        _append_calculation_step(
            calculation_trace,
            stage="APPLY_CHANGE",
            component=(
                "app.service.finance_crisis_service.apply_change_value"
            ),
            inputs={
                "operation": request.change.operation.value,
                "operand": request.change.value,
                "unit": request.change.unit,
                "before_value": target.before_value,
            },
            outputs={
                "after_value": after_value,
                "delta": None,
            },
        )
        _append_calculation_step(
            calculation_trace,
            stage="MAP_PAYMENT_TERMS",
            component=(
                "app.service.finance_handoff."
                "resolve_funding_term_amount"
            ),
            inputs={
                "contract_id": target.record_id,
                "before_terms": target.before_value,
                "after_terms": after_value,
            },
            outputs={
                "funding_term_before": (
                    payment_terms_result.funding_term_before
                ),
                "funding_term_after": (
                    payment_terms_result.funding_term_after
                ),
                "cashflow_effect": payment_terms_result.cashflow_effect,
                "cashflow_recalculated": (
                    payment_terms_result.cashflow_recalculated
                ),
                "requires_confirmation": requires_confirmation,
            },
        )
        calculators_run = [
            "payment_terms_mapping",
            "liquidity_funding",
        ]
        margin_deltas = None
        details: list[CashflowChangeDetail] = []
    elif target.kind == "INVOICE_DUE_DATE":
        after_value = str(validated_change_value)
        cashflow_months = {row["month"] for row in cashflow_before}
        invoice_due_date_result = _invoice_due_date_recalculation(
            scenario_inputs,
            target,
            after_value,
            cashflow_months=cashflow_months,
        )
        invoices = _record_list(scenario_inputs, "invoices")
        invoices[target.record_index][target.field] = after_value
        target_delta = None
        _append_calculation_step(
            calculation_trace,
            stage="APPLY_CHANGE",
            component=(
                "app.service.finance_crisis_service."
                "_validate_invoice_due_date_change"
            ),
            inputs={
                "operation": request.change.operation.value,
                "operand": request.change.value,
                "unit": request.change.unit,
                "before_value": target.before_value,
            },
            outputs={
                "after_value": after_value,
                "delta": None,
            },
        )
        income_by_month = _invoice_income_deltas(invoice_due_date_result)
        income_details = _overlay_invoice_income_deltas(
            scenario_inputs,
            income_by_month,
        )
        _append_calculation_step(
            calculation_trace,
            stage="PROPAGATE_INVOICE_CASHFLOW",
            component=(
                "app.service.finance_crisis_service."
                "_overlay_invoice_income_deltas"
            ),
            inputs={
                "invoice_id": target.record_id,
                "income_by_month": income_by_month,
            },
            outputs={
                "affected_months": _income_cashflow_trace(income_details),
            },
        )
        calculators_run = ["liquidity_funding"]
        margin_deltas = None
        details = []
    elif target.kind == "ORDER_ESTIMATED_COST":
        orders = _record_list(scenario_inputs, "orders")
        contracts = (
            _record_list(scenario_inputs, "contracts")
            if "contracts" in scenario_inputs
            else []
        )
        services = (
            _record_list(scenario_inputs, "services")
            if "services" in scenario_inputs
            else None
        )

        margin_before_payload = _dump(
            analyze_margin(
                deepcopy(orders),
                deepcopy(contracts),
                deepcopy(profile),
                deepcopy(services),
            )
        )
        _append_calculation_step(
            calculation_trace,
            stage="RUN_MARGIN_BASELINE",
            component=(
                "app.tools.FinanceAgent.margin.analyze_margin"
            ),
            inputs={
                "cashflow_version": "BASELINE",
                "order_count": len(orders),
            },
            outputs=_summary(
                margin_before_payload,
                (
                    "portfolio_revenue",
                    "portfolio_cost",
                    "portfolio_margin_amount",
                    "portfolio_margin_pct",
                    "margin_pressure_flag",
                ),
            ),
        )
        order = orders[target.record_index]
        after_value = _number(
            apply_change_value(
                target.before_value,
                request.change.operation,
                request.change.value,
                request.change.unit,
            ),
            label="estimated_cost after change",
        )
        if after_value < 0:
            raise ValueError("estimated_cost cannot be negative")
        order[target.field] = after_value
        target_delta = round(after_value - target.before_value, 2)
        _append_calculation_step(
            calculation_trace,
            stage="APPLY_CHANGE",
            component=(
                "app.service.finance_crisis_service.apply_change_value"
            ),
            inputs={
                "operation": request.change.operation.value,
                "operand": request.change.value,
                "unit": request.change.unit,
                "before_value": target.before_value,
            },
            outputs={
                "after_value": after_value,
                "delta": target_delta,
            },
        )

        margin_after_payload = _dump(
            analyze_margin(orders, contracts, profile, services)
        )
        _append_calculation_step(
            calculation_trace,
            stage="RUN_MARGIN_SCENARIO",
            component=(
                "app.tools.FinanceAgent.margin.analyze_margin"
            ),
            inputs={
                "cashflow_version": "SCENARIO",
                "order_count": len(orders),
            },
            outputs=_summary(
                margin_after_payload,
                (
                    "portfolio_revenue",
                    "portfolio_cost",
                    "portfolio_margin_amount",
                    "portfolio_margin_pct",
                    "margin_pressure_flag",
                ),
            ),
        )
        active_months = _month_range(
            order.get("order_date"),
            order.get("due_date"),
        )
        cost_by_month = _split_evenly(target_delta, active_months)
        _append_calculation_step(
            calculation_trace,
            stage="ALLOCATE_ORDER_COST",
            component=(
                "app.service.finance_crisis_service._split_evenly"
            ),
            inputs={
                "order_id": target.record_id,
                "target_delta": target_delta,
                "start_month": active_months[0],
                "end_month": active_months[-1],
            },
            outputs={"cost_by_month": cost_by_month},
        )
        cashflow_months = {row["month"] for row in cashflow_before}
        details = _overlay_cost_deltas(scenario_inputs, cost_by_month)
        _append_calculation_step(
            calculation_trace,
            stage="PROPAGATE_CASHFLOW",
            component=(
                "app.service.finance_crisis_service._overlay_cost_deltas"
            ),
            inputs={"cost_by_month": cost_by_month},
            outputs={"affected_months": _cashflow_trace(details)},
        )
        in_horizon = round(
            sum(
                delta
                for month, delta in cost_by_month.items()
                if month in cashflow_months
            ),
            2,
        )
        allocation = CrisisCostAllocation(
            policy="EVEN_BETWEEN_ORDER_AND_DUE_MONTH",
            order_id=target.record_id,
            start_month=active_months[0],
            end_month=active_months[-1],
            months=[
                MonthlyCostAllocation(
                    month=month,
                    delta=delta,
                    in_cashflow_horizon=month in cashflow_months,
                )
                for month, delta in cost_by_month.items()
            ],
            in_horizon_delta=in_horizon,
            out_of_horizon_delta=round(target_delta - in_horizon, 2),
        )
        calculators_run = ["margin_analysis", "liquidity_funding"]
        margin_deltas = _margin_delta(
            margin_before_payload,
            margin_after_payload,
            target.record_id,
        )
    else:
        after_value = _number(
            apply_change_value(
                target.before_value,
                request.change.operation,
                request.change.value,
                request.change.unit,
            ),
            label="direct_cost after change",
        )
        if after_value < 0:
            raise ValueError("direct_cost cannot be negative")
        target_delta = round(after_value - target.before_value, 2)
        _append_calculation_step(
            calculation_trace,
            stage="APPLY_CHANGE",
            component=(
                "app.service.finance_crisis_service.apply_change_value"
            ),
            inputs={
                "operation": request.change.operation.value,
                "operand": request.change.value,
                "unit": request.change.unit,
                "before_value": target.before_value,
            },
            outputs={
                "after_value": after_value,
                "delta": target_delta,
            },
        )
        details = _overlay_cost_deltas(
            scenario_inputs,
            {target.record_id: target_delta},
        )
        _append_calculation_step(
            calculation_trace,
            stage="PROPAGATE_CASHFLOW",
            component=(
                "app.service.finance_crisis_service._overlay_cost_deltas"
            ),
            inputs={
                "cost_by_month": {target.record_id: target_delta},
            },
            outputs={"affected_months": _cashflow_trace(details)},
        )
        calculators_run = ["liquidity_funding"]
        margin_deltas = None

    liquidity_before_payload = _dump(
        analyze_liquidity(cashflow_before, deepcopy(profile))
    )
    _append_calculation_step(
        calculation_trace,
        stage="RUN_LIQUIDITY_BASELINE",
        component=(
            "app.tools.FinanceAgent.liquidity.analyze_liquidity"
        ),
        inputs={
            "cashflow_version": "BASELINE",
            "month_count": len(cashflow_before),
        },
        outputs=_summary(
            liquidity_before_payload,
            (
                "max_reserve_gap",
                "minimum_liquidity_need",
                "funding_need",
                "months_below_reserve",
                "months_negative_cash",
            ),
        ),
    )
    liquidity_after_payload = _dump(
        analyze_liquidity(scenario_inputs["cashflow"], profile)
    )
    _append_calculation_step(
        calculation_trace,
        stage="RUN_LIQUIDITY_SCENARIO",
        component=(
            "app.tools.FinanceAgent.liquidity.analyze_liquidity"
        ),
        inputs={
            "cashflow_version": "SCENARIO",
            "month_count": len(scenario_inputs["cashflow"]),
        },
        outputs=_summary(
            liquidity_after_payload,
            (
                "max_reserve_gap",
                "minimum_liquidity_need",
                "funding_need",
                "months_below_reserve",
                "months_negative_cash",
            ),
        ),
    )

    return FinanceCrisisResult(
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        change_id=request.change.change_id,
        target_key=request.change.target_key,
        requires_confirmation=requires_confirmation,
        calculators_run=calculators_run,
        calculation_trace=calculation_trace,
        before=FinanceCrisisSnapshot(
            target_value=target.before_value,
            margin_analysis=margin_before_payload,
            liquidity_analysis=liquidity_before_payload,
        ),
        after=FinanceCrisisSnapshot(
            target_value=after_value,
            margin_analysis=margin_after_payload,
            liquidity_analysis=liquidity_after_payload,
        ),
        deltas=FinanceCrisisDeltas(
            target_value=target_delta,
            target_changed=after_value != target.before_value,
            cashflow=details,
            cashflow_income=income_details,
            funding_need=round(
                liquidity_after_payload["funding_need"]
                - liquidity_before_payload["funding_need"],
                2,
            ),
            max_reserve_gap=round(
                liquidity_after_payload["max_reserve_gap"]
                - liquidity_before_payload["max_reserve_gap"],
                2,
            ),
            margin_analysis=margin_deltas,
        ),
        allocation=allocation,
        payment_terms=payment_terms_result,
        invoice_due_date=invoice_due_date_result,
        scenario_inputs=scenario_inputs,
    )


def recalculate_finance_crisis_batch(
    request: FinanceCrisisBatchRequest | Mapping[str, Any],
    *,
    finance_log: Mapping[str, Any] | None = None,
    baseline_inputs: Mapping[str, Any] | None = None,
) -> FinanceCrisisBatchResult:
    """Apply an atomic set of Finance cost changes to one baseline.

    Every operation is evaluated against the immutable target baseline. Order
    cost allocations and explicit monthly direct-cost deltas are then summed
    by month and overlaid once. This avoids cross-terms and makes the result
    independent from request ordering.
    """

    if not isinstance(request, FinanceCrisisBatchRequest):
        request = FinanceCrisisBatchRequest.model_validate(request)

    calculation_trace: list[FinanceCalculationStep] = []
    scenario_inputs = _baseline_from_sources(
        request,
        finance_log=finance_log,
        baseline_inputs=baseline_inputs,
    )
    cashflow_before = deepcopy(_normalize_cashflow(scenario_inputs))
    scenario_inputs["cashflow"] = deepcopy(cashflow_before)
    cashflow_months = {row["month"] for row in cashflow_before}

    profile = scenario_inputs.get("profile")
    if profile is not None and not isinstance(profile, dict):
        raise ValueError("baseline_inputs.profile must be an object")

    planned = _plan_batch_changes(
        request,
        scenario_inputs,
        cashflow_months=cashflow_months,
    )
    derived_costs, explicit_costs, combined_costs = _sum_cost_deltas(
        planned
    )
    combined_invoice_income = _sum_invoice_income_deltas(planned)

    overlapping_months = sorted({
        item.target.record_id
        for item in planned
        if item.target.kind == "CASHFLOW_DIRECT_COST"
        and item.delta != 0
        and derived_costs.get(item.target.record_id, 0.0) != 0
    })
    if overlapping_months and not request.allow_stacked_cost_effects:
        raise ValueError(
            "Batch contains estimated_cost allocations and explicit "
            "direct_cost changes for the same month(s): "
            f"{', '.join(overlapping_months)}. Set "
            "allow_stacked_cost_effects=true only when these are independent "
            "business changes."
        )
    unsupported_set_months = sorted({
        item.target.record_id
        for item in planned
        if item.target.kind == "CASHFLOW_DIRECT_COST"
        and item.target.record_id in overlapping_months
        and item.change.operation is ChangeOperation.SET
    })
    if unsupported_set_months:
        raise ValueError(
            "SET cannot be composed with an estimated_cost allocation for "
            "the same direct_cost month because override semantics are "
            "ambiguous: "
            + ", ".join(unsupported_set_months)
        )

    _append_calculation_step(
        calculation_trace,
        stage="VALIDATE_BATCH",
        component=(
            "app.service.finance_crisis_service._plan_batch_changes"
        ),
        inputs={
            "change_count": len(request.changes),
            "allow_stacked_cost_effects": (
                request.allow_stacked_cost_effects
            ),
        },
        outputs={
            "change_ids": [item.change.change_id for item in planned],
            "target_keys": [item.change.target_key for item in planned],
            "composition_policy": "BASELINE_RELATIVE_ADDITIVE",
            "overlapping_months": overlapping_months,
            "payment_change_count": sum(
                item.target.kind == "CONTRACT_PAYMENT_TERMS"
                for item in planned
            ),
            "invoice_due_date_change_count": sum(
                item.target.kind == "INVOICE_DUE_DATE"
                for item in planned
            ),
            "delivery_date_change_count": sum(
                item.target.kind in _DELIVERY_DATE_KINDS
                for item in planned
            ),
        },
    )

    for sequence, item in enumerate(planned, start=1):
        _append_calculation_step(
            calculation_trace,
            stage="RESOLVE_TARGET",
            component=(
                "app.service.finance_crisis_service._resolve_target"
            ),
            inputs={
                "application_sequence": sequence,
                "change_id": item.change.change_id,
                "target_key": item.change.target_key,
            },
            outputs={
                "target_kind": item.target.kind,
                "record_id": item.target.record_id,
                "field": item.target.field,
                "baseline_before": item.target.before_value,
            },
        )
        _append_calculation_step(
            calculation_trace,
            stage="APPLY_CHANGE",
            component=(
                "app.service.finance_crisis_service.apply_change_value"
            ),
            inputs={
                "application_sequence": sequence,
                "change_id": item.change.change_id,
                "operation": item.change.operation.value,
                "operand": item.change.value,
                "unit": item.change.unit,
                "baseline_before": item.target.before_value,
            },
            outputs={
                "change_after": item.changed_value,
                "change_delta": item.delta,
            },
        )
        if item.allocation is not None:
            _append_calculation_step(
                calculation_trace,
                stage="ALLOCATE_ORDER_COST",
                component=(
                    "app.service.finance_crisis_service._split_evenly"
                ),
                inputs={
                    "application_sequence": sequence,
                    "change_id": item.change.change_id,
                    "order_id": item.target.record_id,
                    "target_delta": item.delta,
                },
                outputs={
                    "cost_by_month": item.cost_by_month,
                    "in_horizon_delta": (
                        item.allocation.in_horizon_delta
                    ),
                    "out_of_horizon_delta": (
                        item.allocation.out_of_horizon_delta
                    ),
                },
            )
        if item.payment_terms is not None:
            _append_calculation_step(
                calculation_trace,
                stage="MAP_PAYMENT_TERMS",
                component=(
                    "app.service.finance_handoff."
                    "resolve_funding_term_amount"
                ),
                inputs={
                    "application_sequence": sequence,
                    "change_id": item.change.change_id,
                    "contract_id": item.target.record_id,
                    "before_terms": item.target.before_value,
                    "after_terms": item.changed_value,
                },
                outputs={
                    "funding_term_before": (
                        item.payment_terms.funding_term_before
                    ),
                    "funding_term_after": (
                        item.payment_terms.funding_term_after
                    ),
                    "cashflow_effect": item.payment_terms.cashflow_effect,
                    "cashflow_recalculated": (
                        item.payment_terms.cashflow_recalculated
                    ),
                    "requires_confirmation": (
                        item.payment_terms.requires_confirmation
                    ),
                    "confirmation_reason": (
                        item.payment_terms.confirmation_reason
                    ),
                },
            )
        if item.target.kind in _DELIVERY_DATE_KINDS:
            _append_calculation_step(
                calculation_trace,
                stage="MAP_DELIVERY_DEADLINE",
                component=(
                    "app.service.finance_crisis_service."
                    "_validate_delivery_date_change"
                ),
                inputs={
                    "application_sequence": sequence,
                    "change_id": item.change.change_id,
                    "record_id": item.target.record_id,
                    "field": item.target.field,
                    "before_date": item.target.before_value,
                },
                outputs={
                    "after_date": item.changed_value,
                    "cashflow_effect": "NONE",
                    "downstream_owner": "RISK_AND_DECISION",
                },
            )
        if item.invoice_due_date is not None:
            _append_calculation_step(
                calculation_trace,
                stage="MAP_INVOICE_DUE_DATE",
                component=(
                    "app.service.finance_crisis_service."
                    "_invoice_due_date_recalculation"
                ),
                inputs={
                    "application_sequence": sequence,
                    "change_id": item.change.change_id,
                    "invoice_id": item.invoice_due_date.invoice_id,
                    "before_due_date": (
                        item.invoice_due_date.before_due_date
                    ),
                    "after_due_date": (
                        item.invoice_due_date.after_due_date
                    ),
                },
                outputs={
                    "invoice_amount": item.invoice_due_date.invoice_amount,
                    "income_by_month": item.income_by_month,
                    "cashflow_effect": (
                        item.invoice_due_date.cashflow_effect
                    ),
                },
            )

    estimated_plans = [
        item
        for item in planned
        if item.target.kind == "ORDER_ESTIMATED_COST"
    ]
    orders_before: list[dict[str, Any]] | None = None
    if estimated_plans:
        orders = _record_list(scenario_inputs, "orders")
        orders_before = deepcopy(orders)
        for item in estimated_plans:
            orders[item.target.record_index][
                item.target.field
            ] = item.changed_value

    payment_plans = [
        item
        for item in planned
        if item.target.kind == "CONTRACT_PAYMENT_TERMS"
    ]
    contracts_before: list[dict[str, Any]] | None = None
    if payment_plans:
        contracts = _record_list(scenario_inputs, "contracts")
        contracts_before = deepcopy(contracts)
        for item in payment_plans:
            contracts[item.target.record_index][
                item.target.field
            ] = item.changed_value

    invoice_due_date_plans = [
        item
        for item in planned
        if item.target.kind == "INVOICE_DUE_DATE"
    ]
    if invoice_due_date_plans:
        invoices = _record_list(scenario_inputs, "invoices")
        for item in invoice_due_date_plans:
            invoices[item.target.record_index][
                item.target.field
            ] = item.changed_value

    invoice_amount_plans = [
        item for item in planned if item.target.kind == "INVOICE_AMOUNT"
    ]
    if invoice_amount_plans:
        invoices = _record_list(scenario_inputs, "invoices")
        for item in invoice_amount_plans:
            invoices[item.target.record_index][
                item.target.field
            ] = item.changed_value

    delivery_date_plans = [
        item
        for item in planned
        if item.target.kind in _DELIVERY_DATE_KINDS
    ]
    for item in delivery_date_plans:
        collection = (
            "orders" if item.target.kind == "ORDER_DUE_DATE" else "contracts"
        )
        _record_list(scenario_inputs, collection)[item.target.record_index][
            item.target.field
        ] = item.changed_value

    cost_plans = [
        item
        for item in planned
        if item.target.kind
        in {"ORDER_ESTIMATED_COST", "CASHFLOW_DIRECT_COST"}
    ]
    cashflow_details: list[CashflowChangeDetail] = []
    cashflow_income_details: list[CashflowIncomeChangeDetail] = []
    if cost_plans:
        _append_calculation_step(
            calculation_trace,
            stage="AGGREGATE_COST_DELTAS",
            component=(
                "app.service.finance_crisis_service._sum_cost_deltas"
            ),
            inputs={
                "composition_policy": "BASELINE_RELATIVE_ADDITIVE",
            },
            outputs={
                "estimated_cost_allocations": derived_costs,
                "explicit_direct_cost_deltas": explicit_costs,
                "combined_cost_deltas": combined_costs,
                "overlapping_months": overlapping_months,
            },
        )
        cashflow_details = _overlay_cost_deltas(
            scenario_inputs,
            combined_costs,
        )
        _append_calculation_step(
            calculation_trace,
            stage="PROPAGATE_CASHFLOW",
            component=(
                "app.service.finance_crisis_service._overlay_cost_deltas"
            ),
            inputs={"cost_by_month": combined_costs},
            outputs={"affected_months": _cashflow_trace(cashflow_details)},
        )
    if combined_invoice_income:
        cashflow_income_details = _overlay_invoice_income_deltas(
            scenario_inputs,
            combined_invoice_income,
        )
        _append_calculation_step(
            calculation_trace,
            stage="PROPAGATE_INVOICE_CASHFLOW",
            component=(
                "app.service.finance_crisis_service."
                "_overlay_invoice_income_deltas"
            ),
            inputs={"income_by_month": combined_invoice_income},
            outputs={
                "affected_months": _income_cashflow_trace(
                    cashflow_income_details
                )
            },
        )

    margin_before_payload: dict[str, Any] | None = None
    margin_after_payload: dict[str, Any] | None = None
    margin_deltas: dict[str, float] | None = None
    if estimated_plans:
        contracts = (
            _record_list(scenario_inputs, "contracts")
            if "contracts" in scenario_inputs
            else []
        )
        services = (
            _record_list(scenario_inputs, "services")
            if "services" in scenario_inputs
            else None
        )
        if orders_before is None:
            raise RuntimeError("Estimated-cost batch lost its order baseline")
        scenario_orders = _record_list(scenario_inputs, "orders")
        baseline_contracts = (
            contracts_before
            if contracts_before is not None
            else deepcopy(contracts)
        )
        margin_before_payload = _dump(
            analyze_margin(
                orders_before,
                baseline_contracts,
                deepcopy(profile),
                deepcopy(services),
            )
        )
        _append_calculation_step(
            calculation_trace,
            stage="RUN_MARGIN_BASELINE",
            component=(
                "app.tools.FinanceAgent.margin.analyze_margin"
            ),
            inputs={
                "cashflow_version": "BASELINE",
                "order_count": len(orders_before),
            },
            outputs=_summary(
                margin_before_payload,
                (
                    "portfolio_revenue",
                    "portfolio_cost",
                    "portfolio_margin_amount",
                    "portfolio_margin_pct",
                    "margin_pressure_flag",
                ),
            ),
        )
        margin_after_payload = _dump(
            analyze_margin(
                scenario_orders,
                contracts,
                profile,
                services,
            )
        )
        _append_calculation_step(
            calculation_trace,
            stage="RUN_MARGIN_SCENARIO",
            component=(
                "app.tools.FinanceAgent.margin.analyze_margin"
            ),
            inputs={
                "cashflow_version": "SCENARIO",
                "order_count": len(scenario_orders),
            },
            outputs=_summary(
                margin_after_payload,
                (
                    "portfolio_revenue",
                    "portfolio_cost",
                    "portfolio_margin_amount",
                    "portfolio_margin_pct",
                    "margin_pressure_flag",
                ),
            ),
        )
        margin_deltas = _batch_margin_delta(
            margin_before_payload,
            margin_after_payload,
            [item.target.record_id for item in estimated_plans],
        )

    liquidity_before_payload = _dump(
        analyze_liquidity(cashflow_before, deepcopy(profile))
    )
    _append_calculation_step(
        calculation_trace,
        stage="RUN_LIQUIDITY_BASELINE",
        component=(
            "app.tools.FinanceAgent.liquidity.analyze_liquidity"
        ),
        inputs={
            "cashflow_version": "BASELINE",
            "month_count": len(cashflow_before),
        },
        outputs=_summary(
            liquidity_before_payload,
            (
                "max_reserve_gap",
                "minimum_liquidity_need",
                "funding_need",
                "months_below_reserve",
                "months_negative_cash",
            ),
        ),
    )
    liquidity_after_payload = _dump(
        analyze_liquidity(scenario_inputs["cashflow"], profile)
    )
    _append_calculation_step(
        calculation_trace,
        stage="RUN_LIQUIDITY_SCENARIO",
        component=(
            "app.tools.FinanceAgent.liquidity.analyze_liquidity"
        ),
        inputs={
            "cashflow_version": "SCENARIO",
            "month_count": len(scenario_inputs["cashflow"]),
        },
        outputs=_summary(
            liquidity_after_payload,
            (
                "max_reserve_gap",
                "minimum_liquidity_need",
                "funding_need",
                "months_below_reserve",
                "months_negative_cash",
            ),
        ),
    )

    scenario_cashflow = {
        str(row["month"]): row
        for row in scenario_inputs["cashflow"]
    }
    applied_changes = [
        FinanceAppliedChangeResult(
            application_sequence=sequence,
            change_id=item.change.change_id,
            target_key=item.change.target_key,
            target_kind=item.target.kind,
            baseline_before=item.target.before_value,
            change_after=item.changed_value,
            change_delta=item.delta,
            scenario_after=(
                item.changed_value
                if item.target.kind
                in {
                    "ORDER_ESTIMATED_COST",
                    "CONTRACT_PAYMENT_TERMS",
                    "INVOICE_DUE_DATE",
                    "INVOICE_AMOUNT",
                    *_DELIVERY_DATE_KINDS,
                }
                else _number(
                    scenario_cashflow[item.target.record_id]["direct_cost"],
                    label=(
                        f"cashflow[{item.target.record_id}]."
                        "direct_cost scenario value"
                    ),
                )
            ),
            allocation=item.allocation,
            payment_terms=item.payment_terms,
            invoice_due_date=item.invoice_due_date,
            planner_change_id=item.change.planner_change_id,
        )
        for sequence, item in enumerate(planned, start=1)
    ]
    calculators_run: list[str] = []
    if estimated_plans:
        calculators_run.append("margin_analysis")
    if payment_plans:
        calculators_run.append("payment_terms_mapping")
    calculators_run.append("liquidity_funding")
    requires_confirmation = any(
        item.payment_terms is not None
        and item.payment_terms.requires_confirmation
        for item in payment_plans
    )
    allocations = [
        item.allocation
        for item in planned
        if item.allocation is not None
    ]

    return FinanceCrisisBatchResult(
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        changes=applied_changes,
        requires_confirmation=requires_confirmation,
        calculators_run=calculators_run,
        calculation_trace=calculation_trace,
        before=FinanceCrisisBatchSnapshot(
            margin_analysis=margin_before_payload,
            liquidity_analysis=liquidity_before_payload,
        ),
        after=FinanceCrisisBatchSnapshot(
            margin_analysis=margin_after_payload,
            liquidity_analysis=liquidity_after_payload,
        ),
        deltas=FinanceCrisisBatchDeltas(
            cashflow=cashflow_details,
            cashflow_income=cashflow_income_details,
            funding_need=round(
                liquidity_after_payload["funding_need"]
                - liquidity_before_payload["funding_need"],
                2,
            ),
            max_reserve_gap=round(
                liquidity_after_payload["max_reserve_gap"]
                - liquidity_before_payload["max_reserve_gap"],
                2,
            ),
            margin_analysis=margin_deltas,
        ),
        allocations=allocations,
        stacked_cost_effects_applied=bool(overlapping_months),
        scenario_inputs=scenario_inputs,
    )


# Short alias kept for callers that treat this as a scenario runner.
run_finance_crisis = recalculate_finance_crisis


__all__ = [
    "apply_change_value",
    "recalculate_finance_crisis",
    "recalculate_finance_crisis_batch",
    "run_finance_crisis",
]
