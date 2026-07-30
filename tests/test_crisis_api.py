from __future__ import annotations

from fastapi.testclient import TestClient

from app import api as api_module
from app.service import crisis_scenario_service
from tests.test_crisis_scenario_service import (
    _context_record,
    _scenario_request,
)


client = TestClient(api_module.app)


class _CrisisService:
    def preview_crisis_impact(self, request):
        return crisis_scenario_service.preview_crisis_impact(
            request,
            context_record=_context_record(),
        )

    def create_crisis_scenario(self, request):
        return crisis_scenario_service.create_crisis_scenario(
            request,
            context_record=_context_record(),
            persist=False,
        )

    @staticmethod
    def load_crisis_scenario(scenario_id):
        return {"scenario_id": scenario_id}

    @staticmethod
    def list_crisis_scenarios(session_id, *, limit=100):
        return [{"baseline_session_id": session_id, "limit": limit}]


def test_crisis_impact_endpoint_only_returns_graph_dependencies(monkeypatch) -> None:
    monkeypatch.setattr(
        api_module,
        "_crisis_scenario_service",
        lambda: _CrisisService(),
    )

    response = client.post(
        "/crisis/impact",
        json={
            "baseline_session_id": 82,
            "graph_id": "CALC-RUN-82",
            "target_key": "cashflow:2026-06:direct_cost",
            "max_depth": 6,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["changed_node"]["canonical_key"] == (
        "cashflow:2026-06:direct_cost"
    )
    assert payload["required_calculators"] == ["liquidity_funding"]
    assert "finance_result" not in payload


def test_crisis_scenario_endpoint_runs_graph_and_finance(monkeypatch) -> None:
    monkeypatch.setattr(
        api_module,
        "_crisis_scenario_service",
        lambda: _CrisisService(),
    )
    request = _scenario_request(
        "order:ORD-007:estimated_cost"
    ).model_dump(mode="json")

    response = client.post("/crisis/scenarios", json=request)

    assert response.status_code == 200
    payload = response.json()
    assert payload["scenario_id"] == "CRISIS-001"
    assert payload["finance_result"]["before"]["target_value"] == 568_000_000
    assert payload["finance_result"]["after"]["target_value"] == 653_200_000
    assert payload["graph_impact"]["required_calculators"] == [
        "liquidity_funding",
        "margin_analysis",
    ]


def test_calculation_graph_publish_endpoint(monkeypatch) -> None:
    class GraphService:
        @staticmethod
        def write_calculation_graph(session_id):
            return {
                "graph_id": f"CALC-RUN-{session_id}",
                "status": "ACTIVE",
                "nodes": 12,
                "edges": 15,
            }

    monkeypatch.setattr(
        api_module,
        "_calculation_graph_service",
        lambda: GraphService(),
    )

    response = client.post("/runs/82/calculation-graph")

    assert response.status_code == 200
    assert response.json()["graph_id"] == "CALC-RUN-82"
