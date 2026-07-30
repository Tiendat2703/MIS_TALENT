"""Deterministic cost-change scenarios for the Finance Agent.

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
    CrisisCostAllocation,
    FinanceCrisisDeltas,
    FinanceCrisisRequest,
    FinanceCrisisResult,
    FinanceCrisisSnapshot,
    MonthlyCostAllocation,
)
from app.tools.FinanceAgent.liquidity import analyze_liquidity
from app.tools.FinanceAgent.margin import analyze_margin


_ORDER_COST_TARGET = re.compile(r"^order:([^:]+):estimated_cost$")
_CASHFLOW_COST_TARGET = re.compile(
    r"^cashflow:(\d{4}-(?:0[1-9]|1[0-2])):direct_cost$"
)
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
    before_value: float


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
    request: FinanceCrisisRequest,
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

    raise ValueError(
        "Unsupported target_key. Expected order:{id}:estimated_cost or "
        "cashflow:{YYYY-MM}:direct_cost"
    )


def _validate_cost_change(request: FinanceCrisisRequest) -> float:
    if request.change.crisis_field is not CrisisField.COST:
        raise ValueError(
            "Finance cost scenario requires crisis_field=cost_change"
        )
    operation = request.change.operation
    if operation in {ChangeOperation.SHIFT_DATE, ChangeOperation.REPLACE}:
        raise ValueError(f"{operation.value} cannot be applied to a cost target")
    result = apply_change_value(
        current_value=0.0,  # validates operation, value, and unit semantics
        operation=operation,
        value=request.change.value,
        unit=request.change.unit,
    )
    return _number(result, label="validated change result")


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

    scenario_inputs = _baseline_from_sources(
        request,
        finance_log=finance_log,
        baseline_inputs=baseline_inputs,
    )
    _validate_cost_change(request)
    target = _resolve_target(scenario_inputs, request.change.target_key)

    cashflow_before = deepcopy(_normalize_cashflow(scenario_inputs))
    profile = scenario_inputs.get("profile")
    if profile is not None and not isinstance(profile, dict):
        raise ValueError("baseline_inputs.profile must be an object")

    margin_before_payload: dict[str, Any] | None = None
    margin_after_payload: dict[str, Any] | None = None
    allocation: CrisisCostAllocation | None = None

    if target.kind == "ORDER_ESTIMATED_COST":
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

        margin_after_payload = _dump(
            analyze_margin(orders, contracts, profile, services)
        )
        target_delta = round(after_value - target.before_value, 2)
        active_months = _month_range(
            order.get("order_date"),
            order.get("due_date"),
        )
        cost_by_month = _split_evenly(target_delta, active_months)
        cashflow_months = {row["month"] for row in cashflow_before}
        details = _overlay_cost_deltas(scenario_inputs, cost_by_month)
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
        details = _overlay_cost_deltas(
            scenario_inputs,
            {target.record_id: target_delta},
        )
        calculators_run = ["liquidity_funding"]
        margin_deltas = None

    liquidity_before_payload = _dump(
        analyze_liquidity(cashflow_before, deepcopy(profile))
    )
    liquidity_after_payload = _dump(
        analyze_liquidity(scenario_inputs["cashflow"], profile)
    )

    return FinanceCrisisResult(
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        change_id=request.change.change_id,
        target_key=request.change.target_key,
        calculators_run=calculators_run,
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
            cashflow=details,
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
        scenario_inputs=scenario_inputs,
    )


# Short alias kept for callers that treat this as a scenario runner.
run_finance_crisis = recalculate_finance_crisis


__all__ = [
    "apply_change_value",
    "recalculate_finance_crisis",
    "run_finance_crisis",
]
