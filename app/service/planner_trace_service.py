"""Project a persisted Crisis scenario envelope into the Planner trace view.

Nothing here recomputes or estimates: every field is read from the envelope the
deterministic Crisis run already wrote, so the "Finance did not run, here is
what it would have had to run" story stays auditable.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.schema.planner_trace import (
    PlannerChangeImpact,
    PlannerGraphSavings,
    PlannerImpactedNode,
    PlannerScenarioTrace,
    PlannerTraceStep,
)


def _finance_tool_names() -> list[str]:
    """The tools a full Finance rerun would call, read from the registry.

    ``prepare_finance_handoff`` lives in the pipeline module and is registered
    only when the agent is built with a handoff surface, which is the shape the
    pipeline actually runs.
    """

    from app.tools.FinanceAgent.tools import FINANCE_TOOLS
    from app.tools.pipeline import prepare_finance_handoff

    names = [tool.name for tool in FINANCE_TOOLS]
    handoff_name = getattr(prepare_finance_handoff, "name", None)
    if handoff_name and handoff_name not in names:
        names.append(handoff_name)
    return names


def _parse_moment(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _as_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _first_step_detail(
    steps: list[dict[str, Any]],
    stage: str,
    key: str,
    default: Any,
) -> Any:
    for step in steps:
        if step.get("stage") == stage:
            value = _as_mapping(step.get("details")).get(key)
            if value is not None:
                return value
    return default


def _build_steps(raw_steps: list[Any]) -> tuple[list[PlannerTraceStep], float]:
    moments = [_parse_moment(_as_mapping(step).get("occurred_at")) for step in raw_steps]
    known = [moment for moment in moments if moment is not None]
    origin = min(known) if known else None

    steps: list[PlannerTraceStep] = []
    for index, raw in enumerate(raw_steps):
        step = _as_mapping(raw)
        moment = moments[index]
        elapsed = (
            (moment - origin).total_seconds() * 1000
            if moment is not None and origin is not None
            else 0.0
        )
        steps.append(
            PlannerTraceStep(
                sequence=int(step.get("sequence") or index + 1),
                stage=str(step.get("stage") or "UNKNOWN"),
                component=str(step.get("component") or "unknown"),
                status=str(step.get("status") or "COMPLETE"),
                occurred_at=moment or datetime.now().astimezone(),
                elapsed_ms=max(0.0, round(elapsed, 3)),
                details=_as_mapping(step.get("details")),
            )
        )

    steps.sort(key=lambda item: item.sequence)
    duration = max((step.elapsed_ms for step in steps), default=0.0)
    return steps, duration


def _build_savings(
    graph_impact: dict[str, Any],
    steps: list[dict[str, Any]],
    calculators_run: list[str],
) -> PlannerGraphSavings:
    node_count = int(_first_step_detail(steps, "BUILD_GRAPH", "node_count", 0) or 0)
    edge_count = int(_first_step_detail(steps, "BUILD_GRAPH", "edge_count", 0) or 0)
    impacted = _as_list(graph_impact.get("impacted_nodes"))
    changed = _as_list(graph_impact.get("changed_nodes"))
    # The seeds are recomputed too: they are the values the Crisis Card sets.
    touched = len(impacted) + len(changed)
    impacted_count = min(touched, node_count) if node_count else touched
    skipped_nodes = max(0, node_count - impacted_count)

    full_rerun = _finance_tool_names()
    ran = list(dict.fromkeys(calculators_run))
    skipped_calculators = [name for name in full_rerun if name not in ran]

    return PlannerGraphSavings(
        graph_node_count=node_count,
        graph_edge_count=edge_count,
        impacted_node_count=impacted_count,
        skipped_node_count=skipped_nodes,
        node_reduction_ratio=(
            round(skipped_nodes / node_count, 4) if node_count else 0.0
        ),
        full_rerun_calculators=full_rerun,
        calculators_run=ran,
        skipped_calculators=skipped_calculators,
        calculator_reduction_ratio=(
            round(len(skipped_calculators) / len(full_rerun), 4)
            if full_rerun
            else 0.0
        ),
    )


def build_scenario_trace(scenario_id: str) -> PlannerScenarioTrace:
    """Load one stored scenario and project its recorded execution."""

    from app.database.crisis_scenario_store import load_crisis_scenario

    entry = load_crisis_scenario(scenario_id)
    payload = _as_mapping(entry.get("result_payload"))
    if not payload:
        raise LookupError(
            f"Crisis scenario has no stored result payload: {scenario_id}"
        )

    execution = _as_mapping(payload.get("execution"))
    raw_steps = [_as_mapping(step) for step in _as_list(execution.get("steps"))]
    steps, duration = _build_steps(raw_steps)

    graph_impact = _as_mapping(payload.get("graph_impact"))
    calculators_run = [str(name) for name in _as_list(payload.get("calculators_run"))]

    impacted_nodes = [
        PlannerImpactedNode(
            canonical_key=str(node.get("canonical_key") or ""),
            node_type=str(node.get("node_type") or "UNKNOWN"),
            depth=int(node.get("depth") or 0),
            calculator=(
                str(node["calculator"]) if node.get("calculator") else None
            ),
            formula_id=(
                str(node["formula_id"]) if node.get("formula_id") else None
            ),
        )
        for node in (_as_mapping(item) for item in _as_list(graph_impact.get("impacted_nodes")))
        if node.get("canonical_key")
    ]

    by_change = [
        PlannerChangeImpact(
            change_id=str(item.get("change_id") or ""),
            target_key=str(item.get("target_key") or ""),
            impacted_node_count=len(_as_list(item.get("impacted_nodes"))),
            required_calculators=[
                str(name) for name in _as_list(item.get("required_calculators"))
            ],
        )
        for item in (_as_mapping(entry) for entry in _as_list(graph_impact.get("by_change")))
        if item.get("change_id") and item.get("target_key")
    ]

    changed_nodes = [
        str(node.get("canonical_key"))
        for node in (_as_mapping(item) for item in _as_list(graph_impact.get("changed_nodes")))
        if node.get("canonical_key")
    ]

    return PlannerScenarioTrace(
        scenario_id=str(payload.get("scenario_id") or scenario_id),
        graph_id=str(payload.get("graph_id") or entry.get("graph_id") or ""),
        baseline_session_id=int(
            payload.get("baseline_session_id")
            or entry.get("baseline_session_id")
            or 0
        ),
        status=str(payload.get("status") or entry.get("status") or "COMPLETE"),
        finance_sdk_agent_called=bool(
            execution.get("finance_sdk_agent_called", False)
        ),
        execution_mode=str(execution.get("mode") or "DETERMINISTIC_FINANCE_ENGINE"),
        graph_mode=str(execution.get("graph_mode") or "CONTEXT_IN_MEMORY"),
        duration_ms=duration,
        steps=steps,
        changed_nodes=changed_nodes,
        impacted_nodes=impacted_nodes,
        by_change=by_change,
        savings=_build_savings(graph_impact, raw_steps, calculators_run),
    )


__all__ = ["build_scenario_trace"]
