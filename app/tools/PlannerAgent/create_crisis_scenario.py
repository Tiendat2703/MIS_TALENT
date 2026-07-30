"""Planner tool boundary for canonical crisis scenario execution."""

from __future__ import annotations

from dataclasses import dataclass

from agents import RunContextWrapper, function_tool

from app.schema.plannerAgent import PlannerScenarioExecutionResult


@dataclass
class PlannerExecutionContext:
    draft_id: str
    baseline_session_id: int
    tool_calls: int = 0
    tool_result: PlannerScenarioExecutionResult | None = None


@function_tool
async def create_crisis_scenario(
    context: RunContextWrapper[PlannerExecutionContext],
    draft_id: str,
    baseline_session_id: int,
) -> dict:
    """Create the confirmed draft's graph-aware Finance scenario."""

    runtime = context.context
    if (
        draft_id != runtime.draft_id
        or baseline_session_id != runtime.baseline_session_id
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
    )
    runtime.tool_result = result
    return result.model_dump(mode="json")

__all__ = ["PlannerExecutionContext", "create_crisis_scenario"]
