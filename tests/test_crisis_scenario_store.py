from __future__ import annotations

from contextlib import contextmanager
import json

import pytest

from app.database import crisis_scenario_store


class _Cursor:
    def __init__(self, responses: list[dict | None]) -> None:
        self.responses = list(responses)
        self.executions: list[tuple[str, tuple]] = []
        self.batch_executions: list[tuple[str, list[tuple]]] = []

    def execute(self, query: str, params: tuple) -> None:
        self.executions.append((query, params))

    def executemany(self, query: str, params: list[tuple]) -> None:
        self.batch_executions.append((query, params))

    def fetchone(self):
        return self.responses.pop(0)


def _transaction(cursor: _Cursor):
    @contextmanager
    def transaction():
        yield cursor

    return transaction


def _save(monkeypatch, existing=None):
    cursor = _Cursor([
        {"finance_change": existing},
        {"session_id": 82},
    ])
    monkeypatch.setattr(
        crisis_scenario_store,
        "transaction_cursor",
        _transaction(cursor),
    )
    saved = crisis_scenario_store.save_crisis_scenario(
        scenario_id="CRISIS-001",
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        request_payload={"change_id": "CHG-001"},
        result_payload={
            "created_at": "2026-07-30T00:00:00Z",
            "execution": {
                "mode": "DETERMINISTIC_FINANCE_ENGINE",
                "finance_sdk_agent_called": False,
                "steps": [{
                    "sequence": 1,
                    "stage": "RECALCULATE_FINANCE",
                    "status": "COMPLETE",
                }],
            },
            "finance_result": {
                "scenario_inputs": {"orders": []},
            },
        },
    )
    return cursor, saved


def test_save_crisis_scenario_appends_json_to_context_finance_change(
    monkeypatch,
) -> None:
    cursor, saved = _save(monkeypatch)

    assert saved["scenario_id"] == "CRISIS-001"
    assert saved["comparison"] == {
        "baseline_path": "finance_pack.baseline_inputs",
        "changed_path": "result_payload.finance_result.scenario_inputs",
    }
    assert 'SELECT "FinanceChange"' in cursor.executions[0][0]
    assert 'SET "FinanceChange" = %s' in cursor.executions[1][0]
    serialized, session_id = cursor.executions[1][1]
    document = json.loads(serialized)
    assert session_id == 82
    assert document["schema_version"] == "finance-change-v1"
    assert document["latest_scenario_id"] == "CRISIS-001"
    assert document["scenarios"] == [saved]
    persisted_trace = document["scenarios"][0]["result_payload"]["execution"]
    assert persisted_trace["finance_sdk_agent_called"] is False
    assert persisted_trace["steps"][0]["stage"] == "RECALCULATE_FINANCE"


def test_save_preserves_history_and_rejects_duplicate_id(monkeypatch) -> None:
    old = {
        "schema_version": "finance-change-v1",
        "latest_scenario_id": "CRISIS-000",
        "scenarios": [{
            "scenario_id": "CRISIS-000",
            "baseline_session_id": 82,
        }],
    }
    cursor, _saved = _save(monkeypatch, json.dumps(old))
    document = json.loads(cursor.executions[1][1][0])
    assert [item["scenario_id"] for item in document["scenarios"]] == [
        "CRISIS-000",
        "CRISIS-001",
    ]

    duplicate = {
        **old,
        "latest_scenario_id": "CRISIS-001",
        "scenarios": [{"scenario_id": "CRISIS-001"}],
    }
    duplicate_cursor = _Cursor([{"finance_change": json.dumps(duplicate)}])
    monkeypatch.setattr(
        crisis_scenario_store,
        "transaction_cursor",
        _transaction(duplicate_cursor),
    )
    with pytest.raises(ValueError, match="already exists"):
        crisis_scenario_store.save_crisis_scenario(
            scenario_id="CRISIS-001",
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            request_payload={},
            result_payload={},
        )
    assert len(duplicate_cursor.executions) == 1


def test_save_batch_scenario_preserves_all_changes_and_combined_inputs(
    monkeypatch,
) -> None:
    cursor = _Cursor([
        {"finance_change": None},
        {"session_id": 82},
    ])
    monkeypatch.setattr(
        crisis_scenario_store,
        "transaction_cursor",
        _transaction(cursor),
    )

    crisis_scenario_store.save_crisis_scenario(
        scenario_id="CRISIS-BATCH-001",
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        request_payload={
            "scenario_kind": "BATCH",
            "changes": [
                {"change_id": "CHG-001"},
                {"change_id": "CHG-002"},
            ],
        },
        result_payload={
            "scenario_kind": "BATCH",
            "created_at": "2026-07-30T00:00:00Z",
            "finance_pack": {
                "baseline_inputs": {
                    "orders": [{"order_id": "ORD-007"}],
                    "cashflow": [{"month": "2026-07"}],
                },
            },
            "finance_result": {
                "changes": [
                    {"change_id": "CHG-001"},
                    {"change_id": "CHG-002"},
                ],
                "scenario_inputs": {
                    "orders": [{"order_id": "ORD-007"}],
                    "cashflow": [{"month": "2026-07"}],
                },
            },
        },
    )

    document = json.loads(cursor.executions[1][1][0])
    entry = document["scenarios"][0]
    assert entry["request_payload"]["scenario_kind"] == "BATCH"
    assert [
        item["change_id"]
        for item in entry["result_payload"]["finance_result"]["changes"]
    ] == ["CHG-001", "CHG-002"]
    assert entry["comparison"]["changed_path"] == (
        "result_payload.finance_pack.baseline_inputs"
    )


def test_list_crisis_scenarios_reads_context_history(monkeypatch) -> None:
    document = {
        "schema_version": "finance-change-v1",
        "latest_scenario_id": "CRISIS-002",
        "scenarios": [
            {"scenario_id": "CRISIS-001", "baseline_session_id": 82},
            {"scenario_id": "CRISIS-002", "baseline_session_id": 82},
        ],
    }
    monkeypatch.setattr(
        crisis_scenario_store,
        "query_db",
        lambda _query, params: [{
            "finance_change": json.dumps(document),
            "session_id": params[0],
        }],
    )

    rows = crisis_scenario_store.list_crisis_scenarios(82)

    assert [row["scenario_id"] for row in rows] == [
        "CRISIS-002",
        "CRISIS-001",
    ]


def test_load_crisis_scenario_finds_entry_across_context_rows(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        crisis_scenario_store,
        "query_db",
        lambda _query: [
            {"session_id": 81, "finance_change": None},
            {
                "session_id": 82,
                "finance_change": json.dumps({
                    "schema_version": "finance-change-v1",
                    "latest_scenario_id": "CRISIS-001",
                    "scenarios": [{
                        "scenario_id": "CRISIS-001",
                        "baseline_session_id": 82,
                    }],
                }),
            },
        ],
    )

    scenario = crisis_scenario_store.load_crisis_scenario("CRISIS-001")

    assert scenario["baseline_session_id"] == 82


def test_load_scenario_inputs_accepts_pack_and_rejects_divergence(
    monkeypatch,
) -> None:
    scenario_inputs = {"orders": [{"order_id": "ORD-007"}]}
    entry = {
        "result_payload": {
            "finance_pack": {"baseline_inputs": scenario_inputs},
            "finance_result": {"scenario_inputs": scenario_inputs},
        },
    }
    monkeypatch.setattr(
        crisis_scenario_store,
        "load_crisis_scenario",
        lambda _scenario_id: entry,
    )

    assert crisis_scenario_store.load_crisis_scenario_inputs(
        "CRISIS-001"
    ) == scenario_inputs

    entry["result_payload"]["finance_result"]["scenario_inputs"] = {
        "orders": [{"order_id": "ORD-999"}],
    }
    with pytest.raises(ValueError, match="do not match"):
        crisis_scenario_store.load_crisis_scenario_inputs("CRISIS-001")


def test_scenario_and_field_audits_share_one_transaction(monkeypatch) -> None:
    cursor = _Cursor([
        {"finance_change": None},
        {"session_id": 82},
    ])
    monkeypatch.setattr(
        crisis_scenario_store,
        "transaction_cursor",
        _transaction(cursor),
    )

    crisis_scenario_store.save_crisis_scenario(
        scenario_id="CRISIS-001",
        baseline_session_id=82,
        graph_id="PLANNER-draft-001-v1",
        request_payload={"draft_id": "draft-001"},
        result_payload={"scenario_inputs": {"orders": []}},
        audit_rows=[{
            "draft_id": "draft-001",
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
            "source_text": "Delay 10 days",
            "parse_confidence": 0.99,
            "baseline_hash": "sha256:test",
        }],
    )

    assert len(cursor.batch_executions) == 1
    query, rows = cursor.batch_executions[0]
    assert "planner_private.crisis_change_audit" in query
    assert rows[0][0] == "CRISIS-001"
    assert rows[0][8:10] == ("ORD-007", "due_date")
