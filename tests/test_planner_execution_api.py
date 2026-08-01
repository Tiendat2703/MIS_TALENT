from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.api import app
from app.database import context_store, crisis_change_audit_store
from app.schema.plannerAgent import PlannerScenarioExecutionResult
from app.service import planner_service

client = TestClient(app)


def _execution_result(
    draft_id: str,
    baseline_session_id: int,
) -> PlannerScenarioExecutionResult:
    return PlannerScenarioExecutionResult(
        draft_id=draft_id,
        scenario_id="CRISIS-PLN-001",
        baseline_session_id=baseline_session_id,
        scenario_session_id=901,
        graph_id=f"CALC-RUN-{baseline_session_id}",
        calculators_run=["margin_analysis", "liquidity_funding"],
        status="COMPLETE",
    )


def test_confirm_endpoint_leaves_baseline_choice_to_the_service(
    monkeypatch,
) -> None:
    """Only the loaded draft names the contract the baseline has to cover.

    Resolving in the endpoint picked the newest run regardless of contract,
    which failed later inside the Crisis adapter with a 422.
    """

    captured = {}

    async def confirm(draft_id, *, baseline_session_id=None):
        captured.update({
            "draft_id": draft_id,
            "baseline_session_id": baseline_session_id,
        })
        return _execution_result(draft_id, 108)

    def unexpected_lookup(contract_id=None):
        raise AssertionError("the endpoint must not resolve the baseline")

    monkeypatch.setattr(planner_service, "confirm_planner_draft", confirm)
    monkeypatch.setattr(
        context_store,
        "load_latest_baseline_session_id",
        unexpected_lookup,
    )
    monkeypatch.delenv("PLANNER_BASELINE_SESSION_ID", raising=False)

    response = client.post("/planner/drafts/draft-001/confirm")

    assert response.status_code == 200
    assert captured == {"draft_id": "draft-001", "baseline_session_id": None}


def test_resolver_asks_for_a_baseline_covering_the_draft_contract(
    monkeypatch,
) -> None:
    seen = {}

    def lookup(contract_id=None):
        seen["contract_id"] = contract_id
        return 108

    monkeypatch.setattr(
        context_store, "load_latest_baseline_session_id", lookup
    )
    monkeypatch.delenv("PLANNER_BASELINE_SESSION_ID", raising=False)

    resolved = planner_service.resolve_planner_baseline_session_id("CON-005")

    assert resolved == 108
    assert seen["contract_id"] == "CON-005"


def test_resolver_without_a_contract_keeps_the_newest_run(monkeypatch) -> None:
    monkeypatch.setattr(
        context_store,
        "load_latest_baseline_session_id",
        lambda contract_id=None: 111,
    )
    monkeypatch.delenv("PLANNER_BASELINE_SESSION_ID", raising=False)

    assert planner_service.resolve_planner_baseline_session_id() == 111


def test_confirm_endpoint_still_auto_executes(monkeypatch) -> None:
    captured = {}

    async def confirm(draft_id, *, baseline_session_id=None):
        captured["draft_id"] = draft_id
        return _execution_result(draft_id, 108)

    monkeypatch.setattr(planner_service, "confirm_planner_draft", confirm)

    response = client.post("/planner/drafts/draft-001/confirm")

    assert response.status_code == 200
    assert response.json()["status"] == "COMPLETE"
    assert response.json()["tool_called"] == "create_crisis_scenario"
    assert response.json()["graph_id"] == "CALC-RUN-108"
    assert response.json()["scenario_session_id"] == 901
    assert captured["draft_id"] == "draft-001"


def test_pinned_baseline_session_skips_the_contract_lookup(monkeypatch) -> None:
    def unexpected_lookup(contract_id=None):
        raise AssertionError("a pinned session must not query the newest run")

    monkeypatch.setattr(
        context_store,
        "load_latest_baseline_session_id",
        unexpected_lookup,
    )
    monkeypatch.setenv("PLANNER_BASELINE_SESSION_ID", "92")

    assert planner_service.resolve_planner_baseline_session_id("CON-005") == 92


def test_confirm_endpoint_allows_explicit_baseline_override(monkeypatch) -> None:
    async def confirm(draft_id, *, baseline_session_id):
        return _execution_result(draft_id, baseline_session_id)

    monkeypatch.setattr(planner_service, "confirm_planner_draft", confirm)

    response = client.post(
        "/planner/drafts/draft-001/confirm",
        json={"baseline_session_id": 82},
    )

    assert response.status_code == 200
    assert response.json()["baseline_session_id"] == 82


def test_execute_endpoint_is_retry_and_rejects_reference_date(monkeypatch) -> None:
    calls: list[tuple[str, int]] = []

    async def execute(draft_id, *, baseline_session_id):
        calls.append((draft_id, baseline_session_id))
        return _execution_result(draft_id, baseline_session_id)

    monkeypatch.setattr(planner_service, "execute_planner_draft", execute)

    response = client.post(
        "/planner/drafts/draft-001/execute",
        json={"baseline_session_id": 82},
    )
    rejected = client.post(
        "/planner/drafts/draft-001/execute",
        json={
            "baseline_session_id": 82,
            "reference_date": "2026-07-30",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "COMPLETE"
    assert calls == [("draft-001", 82)]
    assert rejected.status_code == 422


def test_audit_endpoint_returns_field_level_changes(monkeypatch) -> None:
    now = datetime.now(UTC)
    monkeypatch.setattr(
        crisis_change_audit_store,
        "list_change_audits",
        lambda _scenario_id: [{
            "audit_id": 1,
            "scenario_id": "CRISIS-PLN-001",
            "draft_id": "draft-001",
            "baseline_session_id": 82,
            "after_session_id": 901,
            "contract_id": "CON-005",
            "change_id": "change-1",
            "crisis_field": "deadline_change",
            "business_field": "deadline",
            "target_table": "orders",
            "target_record_id": "ORD-007",
            "target_column": "due_date",
            "operation": "DELAY_BY",
            "unit": "DAYS",
            "requested_value": 10,
            "before_value": "2026-09-15",
            "after_value": "2026-09-25",
            "source_text": "Delay by 10 days",
            "parse_confidence": 0.99,
            "baseline_hash": "sha256:test",
            "execution_status": "RUNNING",
            "error_message": None,
            "created_at": now,
            "updated_at": now,
        }],
    )

    response = client.get("/crisis/scenarios/CRISIS-PLN-001/changes")

    assert response.status_code == 200
    assert response.json()[0]["target_column"] == "due_date"
