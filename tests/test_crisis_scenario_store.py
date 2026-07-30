from __future__ import annotations

from contextlib import contextmanager
import json

import pytest

from app.database import crisis_scenario_store


class _Cursor:
    def __init__(self, responses: list[dict | None]) -> None:
        self.responses = list(responses)
        self.executions: list[tuple[str, tuple]] = []

    def execute(self, query: str, params: tuple) -> None:
        self.executions.append((query, params))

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
