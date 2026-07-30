"""Application contracts for graph-aware Finance Crisis orchestration."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.schema.finance_crisis import FinanceCrisisChange, FinanceCrisisResult
from app.schema.handoff_packs import StrictModel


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


class CrisisScenarioEnvelope(StrictModel):
    scenario_id: str = Field(min_length=1)
    status: Literal["COMPLETE"] = "COMPLETE"
    baseline_session_id: int = Field(gt=0)
    graph_id: str = Field(min_length=1)
    created_at: datetime
    baseline_metadata: dict[str, Any]
    change: FinanceCrisisChange
    graph_impact: dict[str, Any]
    finance_result: FinanceCrisisResult


__all__ = [
    "CrisisImpactRequest",
    "CrisisScenarioCreateRequest",
    "CrisisScenarioEnvelope",
]
