from __future__ import annotations

from fastapi.testclient import TestClient

from app import api as api_module
from app.service import crisis_scenario_service
from tests.test_crisis_scenario_service import (
    _context_record,
    _payment_scenario_request,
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

    def create_crisis_batch_scenario(self, request):
        return crisis_scenario_service.create_crisis_batch_scenario(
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


def test_crisis_scenario_endpoint_replaces_payment_terms(monkeypatch) -> None:
    monkeypatch.setattr(
        api_module,
        "_crisis_scenario_service",
        lambda: _CrisisService(),
    )

    response = client.post(
        "/crisis/scenarios",
        json=_payment_scenario_request().model_dump(mode="json"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "COMPLETE"
    assert payload["change"]["crisis_field"] == "payment_change"
    assert payload["graph_impact"]["changed_node"]["canonical_key"] == (
        "contract:CON-005:payment_terms"
    )
    finance_result = payload["finance_result"]
    assert finance_result["before"]["target_value"] == (
        "Possible LC/trade finance"
    )
    assert finance_result["after"]["target_value"] == "Working capital 40%"
    assert finance_result["payment_terms"]["cashflow_recalculated"] is False
    assert finance_result["payment_terms"]["cashflow_effect"] == (
        "NONE_PAYMENT_TERMS_ONLY"
    )
    assert (
        finance_result["before"]["liquidity_analysis"]
        == finance_result["after"]["liquidity_analysis"]
    )
    assert finance_result["requires_confirmation"] is False


def test_crisis_batch_scenario_endpoint_combines_changes(monkeypatch) -> None:
    monkeypatch.setattr(
        api_module,
        "_crisis_scenario_service",
        lambda: _CrisisService(),
    )

    response = client.post(
        "/crisis/scenarios/batch",
        json={
            "scenario_kind": "BATCH",
            "scenario_id": "CRISIS-BATCH-001",
            "baseline_session_id": 82,
            "graph_id": "CALC-RUN-82",
            "allow_stacked_cost_effects": True,
            "changes": [
                {
                    "change_id": "CHG-ESTIMATED",
                    "target_key": "order:ORD-007:estimated_cost",
                    "operation": "INCREASE_PERCENT",
                    "value": 15,
                    "unit": "PERCENT",
                    "source_text": "Chi phí dự kiến tăng 15%",
                    "parse_confidence": 0.97,
                },
                {
                    "change_id": "CHG-DIRECT",
                    "target_key": "cashflow:2026-06:direct_cost",
                    "operation": "ADD",
                    "value": 5_000_000,
                    "unit": "VND",
                    "source_text": "Chi phí trực tiếp tháng 6 tăng 5 triệu",
                    "parse_confidence": 0.96,
                },
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["scenario_kind"] == "BATCH"
    assert payload["scenario_id"] == "CRISIS-BATCH-001"
    assert len(payload["finance_result"]["changes"]) == 2
    assert payload["graph_impact"]["required_calculators"] == [
        "liquidity_funding",
        "margin_analysis",
    ]


def test_calculation_graph_publish_endpoint(monkeypatch) -> None:
    class GraphService:
        @staticmethod
        def write_contract_calculation_graphs(session_id):
            return {
                "graph_id": "CALC-CONTRACT-CON-005",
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
    assert response.json()["graph_id"] == "CALC-CONTRACT-CON-005"


def test_scenario_approval_endpoints_use_scenario_namespace(monkeypatch) -> None:
    calls: list[tuple] = []

    class ScenarioApprovalService:
        @staticmethod
        async def list_scenario_approvals(scenario_id):
            calls.append(("list", scenario_id))
            return [{
                "approval_id": "APR-AFTER-1",
                "contract_id": "CON-005",
                "status": "pending",
            }]

        @staticmethod
        async def submit_scenario_approval(
            scenario_id,
            approval_id,
            approved,
        ):
            calls.append(("submit", scenario_id, approval_id, approved))
            return {
                "scenario_id": scenario_id,
                "approval_id": approval_id,
                "approved": approved,
                "decision_result": {"decisions": []},
            }

    monkeypatch.setattr(
        api_module,
        "_scenario_approval_service",
        lambda: ScenarioApprovalService(),
    )

    listed = client.get("/crisis/scenarios/CRISIS-001/approvals")
    submitted = client.post(
        "/crisis/scenarios/CRISIS-001/approvals/APR-AFTER-1",
        params={"approved": True},
    )

    assert listed.status_code == 200
    assert listed.json()[0]["approval_id"] == "APR-AFTER-1"
    assert submitted.status_code == 200
    assert submitted.json()["approved"] is True
    assert calls == [
        ("list", "CRISIS-001"),
        ("submit", "CRISIS-001", "APR-AFTER-1", True),
    ]
