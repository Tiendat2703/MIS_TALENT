"""Planner tool boundary for canonical crisis scenario execution."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from agents import RunContextWrapper, function_tool


@dataclass
class PlannerExecutionContext:
    draft_id: str
    baseline_session_id: int
    reference_date: date | None
    tool_calls: int = 0


@function_tool
async def create_crisis_scenario(
    context: RunContextWrapper[PlannerExecutionContext],
    draft_id: str,
    baseline_session_id: int,
    reference_date: str | None = None,
) -> dict:
    """Create the confirmed draft scenario and start its validated pipeline."""

    runtime = context.context
    expected_reference = (
        runtime.reference_date.isoformat() if runtime.reference_date else None
    )
    if (
        draft_id != runtime.draft_id
        or baseline_session_id != runtime.baseline_session_id
        or reference_date != expected_reference
    ):
        raise ValueError("Tool arguments do not match the backend execution context")
    if runtime.tool_calls:
        raise RuntimeError("create_crisis_scenario may be called only once")
    runtime.tool_calls += 1

    from app.service.planner_execution_service import (
        execute_confirmed_planner_draft,
    )

    result = await execute_confirmed_planner_draft(
        draft_id=draft_id,
        baseline_session_id=baseline_session_id,
        reference_date=(
            date.fromisoformat(reference_date) if reference_date else None
        ),
    )
    return result.model_dump(mode="json")

__all__ = ["PlannerExecutionContext", "create_crisis_scenario"]
