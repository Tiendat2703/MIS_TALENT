"""Strict contracts for deterministic Finance crisis scenarios.

The request identifies one canonical calculation-graph input.  The service
applies that change to an immutable Finance baseline snapshot and returns a new
scenario; it never mutates the baseline stored in
``public.context.finance_pack``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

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
    crisis_field: Literal[
        CrisisField.COST,
        CrisisField.PAYMENT,
        CrisisField.DEADLINE,
    ] = CrisisField.COST
    source_text: str | None = None
    parse_confidence: float | None = Field(default=None, ge=0, le=1)
    # Preserve the logical Planner change when one user change expands into
    # multiple graph targets.
    planner_change_id: str | None = Field(default=None, min_length=1)


class FinanceCrisisRequest(StrictModel):
    """Inputs required to run a scenario against one persisted baseline."""

    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    change: FinanceCrisisChange


class FinanceCrisisBatchRequest(StrictModel):
    """One atomic scenario containing one or more independent Finance changes."""

    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    # An empty batch is a valid "condition only" scenario: the snapshot is
    # re-measured so Risk/Decision compare against the same formulas.
    changes: list[FinanceCrisisChange] = Field(default_factory=list)
    allow_stacked_cost_effects: bool = False

    @model_validator(mode="after")
    def validate_unique_changes(self) -> "FinanceCrisisBatchRequest":
        change_ids = [change.change_id for change in self.changes]
        if len(change_ids) != len(set(change_ids)):
            raise ValueError("Finance crisis batch contains duplicate change_id values")

        target_keys = [change.target_key for change in self.changes]
        if len(target_keys) != len(set(target_keys)):
            raise ValueError("Finance crisis batch contains duplicate target_key values")
        return self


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


class CashflowIncomeChangeDetail(StrictModel):
    """One monthly receipt movement caused by an invoice due-date change."""

    month: str
    expected_cash_in_delta: float
    cumulative_expected_cash_in_delta: float
    expected_cash_in_before: float
    expected_cash_in_after: float
    projected_closing_cash_before: float
    projected_closing_cash_after: float


class InvoiceDueDateRecalculation(StrictModel):
    """Auditable movement of one unpaid invoice between forecast months."""

    invoice_id: str = Field(min_length=1)
    before_due_date: str
    after_due_date: str
    invoice_amount: float
    old_month: str
    new_month: str
    old_month_in_horizon: bool
    new_month_in_horizon: bool
    cashflow_effect: Literal["MOVE_EXPECTED_CASH_IN"] = (
        "MOVE_EXPECTED_CASH_IN"
    )
    cashflow_recalculated: Literal[True] = True


class PaymentTermsRecalculation(StrictModel):
    """Finance mapping for a payment-method/terms text replacement."""

    contract_id: str = Field(min_length=1)
    before_terms: str = Field(min_length=1)
    after_terms: str = Field(min_length=1)
    funding_term_before: dict[str, Any] | None = None
    funding_term_after: dict[str, Any] | None = None
    cashflow_effect: Literal["NONE_PAYMENT_TERMS_ONLY"] = (
        "NONE_PAYMENT_TERMS_ONLY"
    )
    cashflow_recalculated: Literal[False] = False
    requires_confirmation: Literal[False] = False
    confirmation_reason: str | None = None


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
    target_value: float | None = None
    target_changed: bool = True
    cashflow: list[CashflowChangeDetail] = Field(default_factory=list)
    cashflow_income: list[CashflowIncomeChangeDetail] = Field(
        default_factory=list
    )
    funding_need: float
    max_reserve_gap: float
    margin_analysis: dict[str, float] | None = None


class FinanceAppliedChangeResult(StrictModel):
    """Auditable outcome of applying one change inside an atomic batch."""

    application_sequence: int = Field(gt=0)
    change_id: str = Field(min_length=1)
    target_key: str = Field(min_length=1)
    target_kind: Literal[
        "ORDER_ESTIMATED_COST",
        "CASHFLOW_DIRECT_COST",
        "CONTRACT_PAYMENT_TERMS",
        "INVOICE_DUE_DATE",
        # A customer paying only part of an open invoice: the receipt keeps its
        # month, the amount landing in it shrinks.
        "INVOICE_AMOUNT",
        "ORDER_DUE_DATE",
        "CONTRACT_END_DATE",
    ]
    baseline_before: str | int | float
    change_after: str | int | float
    change_delta: float | None = None
    scenario_after: str | int | float
    allocation: CrisisCostAllocation | None = None
    payment_terms: PaymentTermsRecalculation | None = None
    invoice_due_date: InvoiceDueDateRecalculation | None = None
    planner_change_id: str | None = Field(default=None, min_length=1)


class FinanceCrisisBatchSnapshot(StrictModel):
    margin_analysis: dict[str, Any] | None = None
    liquidity_analysis: dict[str, Any]


class FinanceCrisisBatchDeltas(StrictModel):
    cashflow: list[CashflowChangeDetail] = Field(default_factory=list)
    cashflow_income: list[CashflowIncomeChangeDetail] = Field(
        default_factory=list
    )
    funding_need: float
    max_reserve_gap: float
    margin_analysis: dict[str, float] | None = None


class FinanceCalculationStep(StrictModel):
    """One completed deterministic operation in a Finance Crisis replay."""

    sequence: int = Field(gt=0)
    stage: str = Field(min_length=1)
    component: str = Field(min_length=1)
    status: Literal["COMPLETE"] = "COMPLETE"
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)


class FinanceCrisisResult(StrictModel):
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    change_id: str = Field(min_length=1)
    target_key: str = Field(min_length=1)
    execution_mode: Literal["DETERMINISTIC_FINANCE_ENGINE"] = (
        "DETERMINISTIC_FINANCE_ENGINE"
    )
    # Crisis replays call Finance-owned deterministic functions directly. They
    # do not invoke Runner.run() or the SDK Finance_Agent.
    finance_sdk_agent_called: Literal[False] = False
    requires_confirmation: bool = False
    calculators_run: list[str] = Field(min_length=1)
    calculation_trace: list[FinanceCalculationStep] = Field(min_length=1)
    before: FinanceCrisisSnapshot
    after: FinanceCrisisSnapshot
    deltas: FinanceCrisisDeltas
    allocation: CrisisCostAllocation | None = None
    payment_terms: PaymentTermsRecalculation | None = None
    invoice_due_date: InvoiceDueDateRecalculation | None = None
    scenario_inputs: dict[str, Any]


class FinanceCrisisBatchResult(StrictModel):
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    execution_mode: Literal["DETERMINISTIC_FINANCE_ENGINE"] = (
        "DETERMINISTIC_FINANCE_ENGINE"
    )
    # Batch replays use the same Finance-owned deterministic functions as a
    # single replay and never invoke Runner.run() or the SDK Finance_Agent.
    finance_sdk_agent_called: Literal[False] = False
    requires_confirmation: bool = False
    # Empty for a condition-only scenario, which re-measures the same snapshot
    # so Risk and Decision can be compared against the baseline session.
    changes: list[FinanceAppliedChangeResult] = Field(default_factory=list)
    calculators_run: list[str] = Field(min_length=1)
    calculation_trace: list[FinanceCalculationStep] = Field(min_length=1)
    before: FinanceCrisisBatchSnapshot
    after: FinanceCrisisBatchSnapshot
    deltas: FinanceCrisisBatchDeltas
    allocations: list[CrisisCostAllocation] = Field(default_factory=list)
    stacked_cost_effects_applied: bool
    scenario_inputs: dict[str, Any]


__all__ = [
    "CashflowChangeDetail",
    "CashflowIncomeChangeDetail",
    "CrisisCostAllocation",
    "FinanceAppliedChangeResult",
    "FinanceCalculationStep",
    "FinanceCrisisBatchDeltas",
    "FinanceCrisisBatchRequest",
    "FinanceCrisisBatchResult",
    "FinanceCrisisBatchSnapshot",
    "FinanceCrisisChange",
    "FinanceCrisisDeltas",
    "FinanceCrisisRequest",
    "FinanceCrisisResult",
    "FinanceCrisisSnapshot",
    "InvoiceDueDateRecalculation",
    "MonthlyCostAllocation",
    "PaymentTermsRecalculation",
]
