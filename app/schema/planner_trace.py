"""Read-only projection of a stored Crisis scenario for the Planner UI.

The Planner execution agent owns ``PlannerScenarioExecutionResult`` as its
structured output, so it must stay small. Everything a reviewer needs to see
*how* the scenario was computed is served separately by this contract, built
from the envelope already persisted in ``context."FinanceChange"``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from app.schema.handoff_packs import StrictModel


class PlannerTraceStep(StrictModel):
    """One recorded stage of the deterministic Crisis run."""

    sequence: int = Field(gt=0)
    stage: str = Field(min_length=1)
    component: str = Field(min_length=1)
    status: str = Field(min_length=1)
    occurred_at: datetime
    # Offset from the first step, so the UI can pace a replay without
    # re-deriving it from absolute timestamps.
    elapsed_ms: float = Field(ge=0)
    details: dict[str, Any] = Field(default_factory=dict)


class PlannerImpactedNode(StrictModel):
    canonical_key: str = Field(min_length=1)
    node_type: str = Field(min_length=1)
    depth: int = Field(ge=0)
    calculator: str | None = None
    formula_id: str | None = None


class PlannerChangeImpact(StrictModel):
    """Per-change slice of the dependency closure."""

    change_id: str = Field(min_length=1)
    target_key: str = Field(min_length=1)
    impacted_node_count: int = Field(ge=0)
    required_calculators: list[str] = Field(default_factory=list)


class PlannerGraphSavings(StrictModel):
    """What the graph let the run skip, measured against a full Finance rerun.

    ``full_rerun_calculators`` is the live Finance agent tool registry, not a
    hardcoded guess, so the comparison stays honest when tools change.
    """

    graph_node_count: int = Field(ge=0)
    graph_edge_count: int = Field(ge=0)
    impacted_node_count: int = Field(ge=0)
    skipped_node_count: int = Field(ge=0)
    node_reduction_ratio: float = Field(ge=0, le=1)
    full_rerun_calculators: list[str] = Field(default_factory=list)
    calculators_run: list[str] = Field(default_factory=list)
    skipped_calculators: list[str] = Field(default_factory=list)
    calculator_reduction_ratio: float = Field(ge=0, le=1)


class PlannerScenarioTrace(StrictModel):
    scenario_id: str = Field(min_length=1)
    graph_id: str = Field(min_length=1)
    baseline_session_id: int = Field(gt=0)
    status: str = Field(min_length=1)
    finance_sdk_agent_called: bool
    execution_mode: str = Field(min_length=1)
    graph_mode: str = Field(min_length=1)
    duration_ms: float = Field(ge=0)
    steps: list[PlannerTraceStep] = Field(default_factory=list)
    changed_nodes: list[str] = Field(default_factory=list)
    impacted_nodes: list[PlannerImpactedNode] = Field(default_factory=list)
    by_change: list[PlannerChangeImpact] = Field(default_factory=list)
    savings: PlannerGraphSavings


__all__ = [
    "PlannerChangeImpact",
    "PlannerGraphSavings",
    "PlannerImpactedNode",
    "PlannerScenarioTrace",
    "PlannerTraceStep",
]
