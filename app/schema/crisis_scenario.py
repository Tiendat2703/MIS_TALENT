"""Application contracts for graph-aware Finance Crisis orchestration."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.schema.crisis_condition import (
    CrisisConditionChange,
    CrisisConditionOutcome,
)
from app.schema.crisis_scope import ScopeCrisisChange, ScopeCrisisOutcome
from app.schema.finance_crisis import (
    FinanceCrisisBatchResult,
    FinanceCrisisChange,
    FinanceCrisisResult,
)
from app.schema.handoff_packs import FinanceBatchPack, StrictModel
from app.schema.plannerAgent import PlannerInputSource


class CrisisImpactRequest(StrictModel):
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    target_key: str = Field(min_length=1)
    scope_id: str | None = None
    max_depth: int = Field(default=6, ge=1, le=12)


class CrisisScenarioCreateRequest(StrictModel):
    scenario_id: str | None = Field(default=None, min_length=1)
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    change: FinanceCrisisChange
    max_depth: int = Field(default=6, ge=1, le=12)


class CrisisBatchScenarioCreateRequest(StrictModel):
    scenario_kind: Literal["BATCH"] = "BATCH"
    scenario_id: str | None = Field(default=None, min_length=1)
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    # A Crisis Card may carry only finance_condition_change lines, which move
    # Decision terms without touching any Finance calculator input.
    changes: list[FinanceCrisisChange] = Field(default_factory=list)
    condition_changes: list[CrisisConditionChange] = Field(default_factory=list)
    scope_changes: list[ScopeCrisisChange] = Field(default_factory=list)
    allow_stacked_cost_effects: bool = False
    max_depth: int = Field(default=6, ge=1, le=12)
    draft_id: str | None = Field(default=None, min_length=1)
    draft_version: int | None = Field(default=None, ge=0)
    baseline_hash: str | None = Field(default=None, min_length=1)
    input_source: PlannerInputSource = "PLANNER_AGENT"

    @model_validator(mode="after")
    def validate_unique_changes(self) -> "CrisisBatchScenarioCreateRequest":
        if not self.changes and not self.condition_changes and not self.scope_changes:
            raise ValueError("Crisis scenario requires at least one change")

        change_ids = [change.change_id for change in self.changes]
        change_ids.extend(
            change.change_id for change in self.condition_changes
        )
        change_ids.extend(change.change_id for change in self.scope_changes)
        if len(change_ids) != len(set(change_ids)):
            raise ValueError("Finance crisis batch contains duplicate change_id values")

        target_keys = [change.target_key for change in self.changes]
        if len(target_keys) != len(set(target_keys)):
            raise ValueError("Finance crisis batch contains duplicate target_key values")
        return self


class CrisisTraceStep(StrictModel):
    sequence: int = Field(gt=0)
    stage: str = Field(min_length=1)
    component: str = Field(min_length=1)
    status: Literal["COMPLETE", "SKIPPED"]
    occurred_at: datetime
    details: dict[str, Any] = Field(default_factory=dict)


class CrisisExecution(StrictModel):
    mode: Literal["DETERMINISTIC_FINANCE_ENGINE"] = (
        "DETERMINISTIC_FINANCE_ENGINE"
    )
    finance_sdk_agent_called: Literal[False] = False
    graph_mode: Literal["CONTEXT_IN_MEMORY"] = "CONTEXT_IN_MEMORY"
    steps: list[CrisisTraceStep] = Field(min_length=1)


class CrisisScenarioEnvelope(StrictModel):
    scenario_id: str = Field(min_length=1)
    status: Literal["COMPLETE", "REQUIRES_CONFIRMATION"] = "COMPLETE"
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    created_at: datetime
    baseline_metadata: dict[str, Any]
    change: FinanceCrisisChange
    graph_impact: dict[str, Any]
    finance_result: FinanceCrisisResult
    execution: CrisisExecution


class CrisisBatchScenarioEnvelope(StrictModel):
    scenario_kind: Literal["BATCH"] = "BATCH"
    scenario_id: str = Field(min_length=1)
    status: Literal["COMPLETE", "REQUIRES_CONFIRMATION"] = "COMPLETE"
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    created_at: datetime
    input_source: PlannerInputSource = "PLANNER_AGENT"
    baseline_metadata: dict[str, Any]
    changes: list[FinanceCrisisChange] = Field(default_factory=list)
    condition_changes: list[CrisisConditionChange] = Field(default_factory=list)
    condition_outcomes: list[CrisisConditionOutcome] = Field(
        default_factory=list
    )
    scope_changes: list[ScopeCrisisChange] = Field(default_factory=list)
    scope_outcomes: list[ScopeCrisisOutcome] = Field(default_factory=list)
    graph_impact: dict[str, Any]
    finance_result: FinanceCrisisBatchResult
    calculators_run: list[str] = Field(min_length=1)
    calculation_trace: list[dict[str, Any]] = Field(min_length=1)
    finance_pack: FinanceBatchPack
    execution: CrisisExecution


__all__ = [
    "CrisisBatchScenarioCreateRequest",
    "CrisisBatchScenarioEnvelope",
    "CrisisConditionChange",
    "CrisisConditionOutcome",
    "ScopeCrisisChange",
    "ScopeCrisisOutcome",
    "CrisisImpactRequest",
    "CrisisExecution",
    "CrisisScenarioCreateRequest",
    "CrisisScenarioEnvelope",
    "CrisisTraceStep",
]
