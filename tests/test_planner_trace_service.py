from __future__ import annotations

import pytest

from app.service import planner_trace_service


def _entry(
    *,
    steps: list[dict] | None = None,
    graph_impact: dict | None = None,
    calculators_run: list[str] | None = None,
) -> dict:
    """One persisted scenario entry shaped like ``save_crisis_scenario`` writes."""

    return {
        "scenario_id": "CRISIS-TEST-0001",
        "baseline_session_id": 108,
        "graph_id": "CALC-RUN-108",
        "status": "COMPLETE",
        "result_payload": {
            "scenario_id": "CRISIS-TEST-0001",
            "baseline_session_id": 108,
            "graph_id": "CALC-RUN-108",
            "status": "COMPLETE",
            "calculators_run": (
                ["margin_analysis"] if calculators_run is None else calculators_run
            ),
            "execution": {
                "mode": "DETERMINISTIC_FINANCE_ENGINE",
                "graph_mode": "CONTEXT_IN_MEMORY",
                "finance_sdk_agent_called": False,
                "steps": steps
                if steps is not None
                else [
                    {
                        "sequence": 1,
                        "stage": "LOAD_CONTEXT",
                        "component": "app.service.crisis_scenario_service._context_record",
                        "status": "COMPLETE",
                        "occurred_at": "2026-08-01T04:03:19.934018Z",
                        "details": {"contract_ids": ["CON-005"]},
                    },
                    {
                        "sequence": 2,
                        "stage": "BUILD_GRAPH",
                        "component": "app.service.calculation_graph_service.parse_calculation_graph_from_context",
                        "status": "COMPLETE",
                        "occurred_at": "2026-08-01T04:03:19.944183Z",
                        "details": {"node_count": 72, "edge_count": 176},
                    },
                ],
            },
            "graph_impact": graph_impact
            if graph_impact is not None
            else {
                "changed_nodes": [
                    {"canonical_key": "order:ORD-007:estimated_cost"},
                ],
                "impacted_nodes": [
                    {
                        "canonical_key": "allocated_order_cost",
                        "node_type": "METRIC",
                        "depth": 1,
                        "calculator": "margin_analysis",
                        "formula_id": "SUM_ORDER_ESTIMATED_COST",
                    },
                    {
                        "canonical_key": "decision",
                        "node_type": "DECISION",
                        "depth": 3,
                        "calculator": None,
                        "formula_id": None,
                    },
                ],
                "by_change": [
                    {
                        "change_id": "change-1::order:ORD-007:estimated_cost",
                        "target_key": "order:ORD-007:estimated_cost",
                        "impacted_nodes": [{"canonical_key": "allocated_order_cost"}],
                        "required_calculators": ["margin_analysis"],
                    },
                ],
                "required_calculators": ["margin_analysis"],
            },
        },
    }


@pytest.fixture
def stored(monkeypatch):
    def _install(entry: dict) -> None:
        import app.database.crisis_scenario_store as store

        monkeypatch.setattr(
            store, "load_crisis_scenario", lambda scenario_id: entry
        )

    return _install


def test_trace_reports_recorded_steps_and_relative_timing(stored):
    stored(_entry())

    trace = planner_trace_service.build_scenario_trace("CRISIS-TEST-0001")

    assert [step.stage for step in trace.steps] == ["LOAD_CONTEXT", "BUILD_GRAPH"]
    assert trace.steps[0].elapsed_ms == 0.0
    # 19.944183 - 19.934018 = 10.165 ms
    assert trace.steps[1].elapsed_ms == pytest.approx(10.165, abs=0.001)
    assert trace.duration_ms == pytest.approx(10.165, abs=0.001)
    assert trace.finance_sdk_agent_called is False
    assert trace.execution_mode == "DETERMINISTIC_FINANCE_ENGINE"


def test_savings_compare_against_the_live_finance_tool_registry(stored):
    stored(_entry())

    savings = planner_trace_service.build_scenario_trace("CRISIS-TEST-0001").savings

    # The full-rerun baseline must be the real registry, not a frozen copy.
    from app.tools.FinanceAgent.tools import FINANCE_TOOLS

    for tool in FINANCE_TOOLS:
        assert tool.name in savings.full_rerun_calculators
    assert "prepare_finance_handoff" in savings.full_rerun_calculators

    assert savings.calculators_run == ["margin_analysis"]
    assert "margin_analysis" not in savings.skipped_calculators
    assert set(savings.skipped_calculators) == set(
        savings.full_rerun_calculators
    ) - {"margin_analysis"}
    # The service rounds to 4 decimals on purpose, so compare at that precision.
    assert savings.calculator_reduction_ratio == pytest.approx(
        len(savings.skipped_calculators) / len(savings.full_rerun_calculators),
        abs=0.0001,
    )


def test_node_savings_count_seeds_as_recomputed(stored):
    stored(_entry())

    savings = planner_trace_service.build_scenario_trace("CRISIS-TEST-0001").savings

    # 2 impacted + 1 changed seed, out of the 72 nodes BUILD_GRAPH recorded.
    assert savings.graph_node_count == 72
    assert savings.graph_edge_count == 176
    assert savings.impacted_node_count == 3
    assert savings.skipped_node_count == 69
    assert savings.node_reduction_ratio == pytest.approx(69 / 72, abs=0.0001)


def test_condition_only_scenario_requires_no_calculator(stored):
    stored(
        _entry(
            calculators_run=[],
            graph_impact={
                "changed_nodes": [],
                "impacted_nodes": [],
                "by_change": [],
                "required_calculators": [],
            },
        )
    )

    trace = planner_trace_service.build_scenario_trace("CRISIS-TEST-0001")

    assert trace.savings.calculators_run == []
    assert trace.savings.impacted_node_count == 0
    assert trace.savings.skipped_node_count == 72
    assert trace.savings.calculator_reduction_ratio == 1.0
    assert trace.by_change == []


def test_missing_result_payload_is_reported_as_lookup_error(stored):
    entry = _entry()
    entry["result_payload"] = {}
    stored(entry)

    with pytest.raises(LookupError, match="no stored result payload"):
        planner_trace_service.build_scenario_trace("CRISIS-TEST-0001")


def test_impacted_node_count_never_exceeds_the_graph(stored):
    """A malformed envelope must not produce a negative skipped count."""

    stored(
        _entry(
            steps=[
                {
                    "sequence": 1,
                    "stage": "BUILD_GRAPH",
                    "component": "x",
                    "status": "COMPLETE",
                    "occurred_at": "2026-08-01T04:03:19.934018Z",
                    "details": {"node_count": 2, "edge_count": 1},
                },
            ],
            graph_impact={
                "changed_nodes": [{"canonical_key": "a"}],
                "impacted_nodes": [
                    {"canonical_key": "b", "node_type": "METRIC", "depth": 1},
                    {"canonical_key": "c", "node_type": "METRIC", "depth": 1},
                    {"canonical_key": "d", "node_type": "METRIC", "depth": 2},
                ],
                "by_change": [],
                "required_calculators": [],
            },
        )
    )

    savings = planner_trace_service.build_scenario_trace("CRISIS-TEST-0001").savings

    assert savings.impacted_node_count == 2
    assert savings.skipped_node_count == 0
    assert 0.0 <= savings.node_reduction_ratio <= 1.0
