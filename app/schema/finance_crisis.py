"""Strict contracts for deterministic Finance crisis scenarios.

The request identifies one canonical calculation-graph input.  The service
applies that change to an immutable Finance baseline snapshot and returns a new
scenario; it never mutates the baseline stored in
``public.context.finance_pack``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from app.schema.calculation_graph import ChangeOperation, CrisisField
from app.schema.handoff_packs import StrictModel


class FinanceCrisisChange(StrictModel):
    """One resolved change ready to be applied to Finance baseline inputs."""

    change_id: str = Field(min_length=1)
    target_key: str = Field(min_length=1)
    operation: ChangeOperation
    value: str | int | float
    unit: str | None = None

    # Optional parse/audit fields make this schema directly compatible with the
    # Crisis Card parsing stage without making them part of the calculation.
    crisis_field: Literal[CrisisField.COST] = CrisisField.COST
    source_text: str | None = None
    parse_confidence: float | None = Field(default=None, ge=0, le=1)


class FinanceCrisisRequest(StrictModel):
    """Inputs required to run a scenario against one persisted baseline."""

    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    change: FinanceCrisisChange


class CashflowChangeDetail(StrictModel):
    month: str
    cost_delta: float
    cumulative_cost_delta: float
    direct_cost_before: float
    direct_cost_after: float
    expected_cash_out_before: float
    expected_cash_out_after: float
    projected_closing_cash_before: float
    projected_closing_cash_after: float


class MonthlyCostAllocation(StrictModel):
    month: str
    delta: float
    in_cashflow_horizon: bool


class CrisisCostAllocation(StrictModel):
    policy: Literal["EVEN_BETWEEN_ORDER_AND_DUE_MONTH"]
    order_id: str
    start_month: str
    end_month: str
    months: list[MonthlyCostAllocation] = Field(min_length=1)
    in_horizon_delta: float
    out_of_horizon_delta: float


class FinanceCrisisSnapshot(StrictModel):
    target_value: str | int | float
    margin_analysis: dict[str, Any] | None = None
    liquidity_analysis: dict[str, Any]


class FinanceCrisisDeltas(StrictModel):
    target_value: float
    cashflow: list[CashflowChangeDetail] = Field(default_factory=list)
    funding_need: float
    max_reserve_gap: float
    margin_analysis: dict[str, float] | None = None


class FinanceCrisisResult(StrictModel):
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    change_id: str = Field(min_length=1)
    target_key: str = Field(min_length=1)
    calculators_run: list[str] = Field(min_length=1)
    before: FinanceCrisisSnapshot
    after: FinanceCrisisSnapshot
    deltas: FinanceCrisisDeltas
    allocation: CrisisCostAllocation | None = None
    scenario_inputs: dict[str, Any]


__all__ = [
    "CashflowChangeDetail",
    "CrisisCostAllocation",
    "FinanceCrisisChange",
    "FinanceCrisisDeltas",
    "FinanceCrisisRequest",
    "FinanceCrisisResult",
    "FinanceCrisisSnapshot",
    "MonthlyCostAllocation",
]
