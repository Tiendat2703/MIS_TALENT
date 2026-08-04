from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from copy import deepcopy
from types import SimpleNamespace

import pytest
from agents.tool_context import ToolContext

from app.Agent import financeAgent as finance_agent
from app.Agent import pipeline
from app.Agent.bus import event_bus
from app.Agent.hooks import AppContext
from app.database import context_store
from app.schema.handoff_packs import FinanceBatchPack
from app.tools import writeLogs
from app.tools import pipeline as handoff_pipeline


def _finance_data() -> dict:
    return {
        "source": "database",
        "scenario": None,
        "invoice_reference_date": date(2026, 7, 30),
        "orders": [
            {
                "order_id": "ORD-007",
                "contract_id": "CON-005",
                "service_id": "SVC-002",
                "order_date": date(2026, 7, 1),
                "due_date": date(2026, 9, 15),
                "status": "In progress",
                "order_revenue": Decimal("800000000"),
                "estimated_cost": Decimal("568000000"),
                "internal_note": "must not enter the replay snapshot",
            },
            {
                "order_id": "ORD-002",
                "contract_id": "CON-001",
                "revenue": 120_000_000,
                "estimated_cost": None,
            },
        ],
        "cashflow": [
            {
                "month": "2026-07",
                "expected_cash_in": 510_000_000,
                "expected_cash_out": 580_000_000,
                "direct_cost": 390_000_000,
                "opex": 120_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": -90_000_000,
                "management_note": "must not enter the replay snapshot",
            },
            {
                "month": "2026-06",
                "expected_cash_in": Decimal("428000000"),
                "expected_cash_out": Decimal("610000000"),
                "direct_cost": Decimal("420000000"),
                "opex": Decimal("122000000"),
                "cash_reserve_minimum": Decimal("550000000"),
                "projected_closing_cash": Decimal("-160000000"),
            },
        ],
        "profile": {
            "target_gross_margin": Decimal("0.28"),
            "company_name": "OPC",
            "confidential_policy": "must not enter the replay snapshot",
        },
        "contracts": [{
            "contract_id": "CON-005",
            "contract_value": Decimal("1000000000"),
            "start_date": date(2026, 6, 1),
            "end_date": date(2026, 12, 31),
            "status": "Active",
            "payment_terms": "30% advance, 70% acceptance",
            "internal_note": "must not enter the replay snapshot",
        }],
        "services": [{"service_id": "SVC-002", "description": "private"}],
        "invoices": [{
            "invoice_id": "INV-006",
            "order_id": "ORD-007",
            "invoice_amount": Decimal("800000000"),
            "issue_date": date(2026, 9, 30),
            "due_date": date(2026, 10, 15),
            "status": "Not issued",
            "internal_note": "must not enter the replay snapshot",
        }],
        "bank_txn": [{"txn_id": "TXN-001"}],
        "customers": [{"customer_id": "CUS-001"}],
    }


def _handoff_finance_data() -> dict:
    return {
        "source": "test",
        "scenario": None,
        "profile": {
            "company_id": "OPC-001",
            "target_gross_margin": 0.28,
        },
        "customers": [{
            "customer_id": "CUS-001",
            "customer_type": "Enterprise",
        }],
        "contracts": [{
            "contract_id": "CON-004",
            "customer_id": "CUS-001",
            "contract_name": "Context baseline test",
            "status": "Active",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "contract_value": 800_000_000,
            "gross_margin": 0.29,
            "payment_terms": "Monthly",
        }],
        "orders": [{
            "order_id": "ORD-007",
            "contract_id": "CON-004",
            "customer_id": "CUS-001",
            "service_id": "SVC-001",
            "order_date": "2026-07-01",
            "due_date": "2026-09-15",
            "status": "In progress",
            "order_revenue": 800_000_000,
            "estimated_cost": 568_000_000,
        }],
        "invoices": [],
        "bank_txn": [],
        "cashflow": [{
            "month": "2026-06",
            "expected_cash_in": 428_000_000,
            "expected_cash_out": 610_000_000,
            "direct_cost": 420_000_000,
            "opex": 122_000_000,
            "cash_reserve_minimum": 550_000_000,
            "projected_closing_cash": -160_000_000,
        }],
        "services": [],
    }


def _seed_snapshot(session_id: int) -> None:
    event_bus.snapshots[str(session_id)] = {
        "started_at": "2026-07-30T00:00:00Z",
        "updated_at": "2026-07-30T00:01:00Z",
        "events": [
            {"agent": "Finance_Agent", "type": "tool_finished"},
            {"agent": "Risk_Agent", "type": "tool_finished"},
        ],
    }


def test_finance_baseline_snapshot_is_minimal_typed_and_deterministic() -> None:
    data = _finance_data()

    snapshot = writeLogs.build_finance_baseline_snapshot(data)
    baseline = snapshot["baseline_inputs"]

    assert [row["order_id"] for row in baseline["orders"]] == [
        "ORD-002",
        "ORD-007",
    ]
    assert baseline["orders"][0] == {
        "order_id": "ORD-002",
        "contract_id": "CON-001",
        "revenue": 120_000_000,
        "estimated_cost": None,
    }
    assert baseline["orders"][1]["order_revenue"] == 800_000_000
    assert baseline["orders"][1]["estimated_cost"] == 568_000_000
    assert baseline["orders"][1]["order_date"] == "2026-07-01"
    assert "internal_note" not in baseline["orders"][1]

    assert [row["month"] for row in baseline["cashflow"]] == [
        "2026-06",
        "2026-07",
    ]
    assert baseline["cashflow"][0]["direct_cost"] == 420_000_000
    assert "management_note" not in baseline["cashflow"][1]
    assert baseline["profile"] == {"target_gross_margin": 0.28}
    assert baseline["contracts"] == [{
        "contract_id": "CON-005",
        "contract_value": 1_000_000_000,
        "start_date": "2026-06-01",
        "end_date": "2026-12-31",
        "status": "Active",
        "payment_terms": "30% advance, 70% acceptance",
    }]
    assert baseline["invoices"] == [{
        "invoice_id": "INV-006",
        "order_id": "ORD-007",
        "invoice_amount": 800_000_000,
        "issue_date": "2026-09-30",
        "due_date": "2026-10-15",
        "status": "Not issued",
    }]
    assert baseline["invoice_reference_date"] == "2026-07-30"
    assert set(baseline) == {
        "orders",
        "cashflow",
        "profile",
        "contracts",
        "invoices",
        "invoice_reference_date",
        "bank_txn",
    }

    metadata = snapshot["baseline_metadata"]
    assert metadata["schema_version"] == "finance-baseline-v3"
    assert metadata["finance_formula_version"] == "finance-formulas-v1"
    assert metadata["source"] == "database"
    assert metadata["record_counts"] == {
        "orders": 2,
        "cashflow": 2,
        "contracts": 1,
        "invoices": 1,
        "bank_txn": 1,
    }
    assert metadata["source_snapshot_hash"].startswith("sha256:")

    reordered = _finance_data()
    reordered["orders"].reverse()
    reordered["cashflow"].reverse()
    assert (
        writeLogs.build_finance_baseline_snapshot(reordered)["baseline_metadata"][
            "source_snapshot_hash"
        ]
        == metadata["source_snapshot_hash"]
    )

    changed = _finance_data()
    changed["orders"][0]["estimated_cost"] = 653_200_000
    assert (
        writeLogs.build_finance_baseline_snapshot(changed)["baseline_metadata"][
            "source_snapshot_hash"
        ]
        != metadata["source_snapshot_hash"]
    )


def test_finance_baseline_v1_without_reference_date_remains_verifiable() -> None:
    data = _finance_data()
    data.pop("invoice_reference_date")

    snapshot = writeLogs.build_finance_baseline_snapshot(data)

    assert snapshot["baseline_metadata"]["schema_version"] == "finance-baseline-v1"
    assert set(snapshot["baseline_inputs"]) == {"orders", "cashflow", "profile"}
    assert writeLogs.verify_finance_baseline_snapshot(snapshot)[
        "schema_version"
    ] == "finance-baseline-v1"


def test_invoice_issue_date_preserves_null_and_omits_absent_source_field() -> None:
    data = _finance_data()
    data["invoices"] = [
        {
            "invoice_id": "INV-NULL",
            "order_id": "ORD-007",
            "invoice_amount": 100,
            "issue_date": None,
            "due_date": "2026-10-15",
            "status": "Not issued",
        },
        {
            "invoice_id": "INV-MISSING",
            "order_id": "ORD-007",
            "invoice_amount": 200,
            "due_date": "2026-11-15",
            "status": "Not issued",
        },
    ]

    invoices = writeLogs.build_finance_baseline_snapshot(data)[
        "baseline_inputs"
    ]["invoices"]
    by_id = {invoice["invoice_id"]: invoice for invoice in invoices}

    assert by_id["INV-NULL"]["issue_date"] is None
    assert "issue_date" not in by_id["INV-MISSING"]


def test_finance_log_keeps_response_and_adds_root_baseline() -> None:
    session_id = 9301
    _seed_snapshot(session_id)
    response = {"portfolio_analysis": {"margin_analysis": {"portfolio_cost": 1}}}

    payload = writeLogs.build_agent_log_payload(
        session_id,
        "finance",
        response,
        finance_data=_finance_data(),
    )

    assert payload["response"] == response
    assert payload["baseline_inputs"]["orders"][1]["order_id"] == "ORD-007"
    assert payload["baseline_metadata"]["source_snapshot_hash"].startswith("sha256:")
    assert [event["agent"] for event in payload["agent_log"]["events"]] == [
        "Finance_Agent"
    ]
    verified = writeLogs.verify_finance_baseline_snapshot(payload)
    assert verified["source_snapshot_hash"] == payload["baseline_metadata"][
        "source_snapshot_hash"
    ]


def test_finance_baseline_verification_detects_mutation() -> None:
    payload = {
        **writeLogs.build_finance_baseline_snapshot(_finance_data()),
        "session_id": 9309,
        "stage": "finance",
        "response": {},
    }
    changed = deepcopy(payload)
    changed["baseline_inputs"]["orders"][1]["estimated_cost"] = 1

    with pytest.raises(ValueError, match="hash mismatch"):
        writeLogs.verify_finance_baseline_snapshot(changed)


def test_legacy_finance_batch_defaults_missing_baseline_fields() -> None:
    pack = FinanceBatchPack.model_validate({
        "contract_ids": ["CON-004"],
        "packs": [{
            "case_id": "CASE-CON-004",
            "contract_id": "CON-004",
            "company_id": "OPC-001",
            "generated_at": "2026-07-30T00:00:00Z",
            "handoff_summary": "Legacy Finance context.",
        }],
    })

    assert pack.baseline_inputs == {}
    assert pack.baseline_metadata == {}


@pytest.mark.asyncio
async def test_prepare_finance_handoff_persists_baseline_in_context_pack(
    monkeypatch,
) -> None:
    session_id = 9310
    data = _handoff_finance_data()
    store = {"data": data}
    await finance_agent._run_steps_deterministic(
        session_id,
        store,
        date(2026, 7, 30),
    )
    captured: dict[str, FinanceBatchPack] = {}

    def fake_insert(_session_id: int, pack: FinanceBatchPack) -> None:
        assert _session_id == session_id
        captured["pack"] = pack

    monkeypatch.setattr(handoff_pipeline, "insert_finance_pack", fake_insert)
    app_context = AppContext(
        document_id="CON-004",
        original_input="Finance baseline handoff test",
        run_id=session_id,
        contract_id="CON-004",
        contract_ids=["CON-004"],
        finance_store=store,
    )
    arguments = json.dumps({
        "session_id": session_id,
        "contract_ids": ["CON-004"],
        "handoff_summary": "Finance facts only.",
    })
    tool_context = ToolContext(
        context=app_context,
        tool_name="prepare_finance_handoff",
        tool_call_id="call-finance-baseline",
        tool_arguments=arguments,
    )

    await handoff_pipeline.prepare_finance_handoff.on_invoke_tool(
        tool_context,
        arguments,
    )

    persisted = captured["pack"]
    assert persisted.baseline_inputs["orders"][0]["estimated_cost"] == 568_000_000
    assert persisted.baseline_inputs["cashflow"][0]["direct_cost"] == 420_000_000
    assert persisted.baseline_metadata["record_counts"] == {
        "orders": 1,
        "cashflow": 1,
        "contracts": 1,
        "invoices": 0,
        "bank_txn": 0,
    }
    assert persisted.baseline_inputs["contracts"][0]["payment_terms"] == "Monthly"
    assert persisted.baseline_inputs["invoice_reference_date"] == "2026-07-30"
    assert writeLogs.verify_finance_baseline_snapshot(
        persisted.model_dump(mode="json")
    )["source_snapshot_hash"] == persisted.baseline_metadata[
        "source_snapshot_hash"
    ]
    assert app_context.finance_store["finance_pack"] is persisted


@pytest.mark.asyncio
async def test_standalone_finance_run_persists_baseline_in_context_pack(
    monkeypatch,
) -> None:
    session_id = 9311
    data = _handoff_finance_data()
    captured: dict[str, FinanceBatchPack] = {}
    monkeypatch.setenv("FINANCE_SKIP_LLM", "true")
    monkeypatch.setattr(finance_agent, "load_all", lambda: deepcopy(data))
    monkeypatch.setattr(context_store, "validate_pipeline_schema", lambda: None)
    monkeypatch.setattr(
        context_store,
        "insert_finance_pack",
        lambda _session_id, pack: captured.update(pack=pack),
    )
    monkeypatch.setattr(
        writeLogs,
        "persist_agent_stage_log",
        lambda *_args, **_kwargs: {"status": "upserted"},
    )

    await finance_agent.run_finance_agent(
        run_id=session_id,
        contract_id="CON-004",
        reference_date=date(2026, 7, 30),
        persist_context=True,
    )

    persisted = captured["pack"]
    assert persisted.baseline_inputs["orders"][0]["order_id"] == "ORD-007"
    assert persisted.baseline_inputs["cashflow"][0][
        "projected_closing_cash"
    ] == -160_000_000
    assert persisted.baseline_metadata["source"] == "test"
    assert persisted.baseline_metadata["schema_version"] == "finance-baseline-v3"
    assert persisted.baseline_inputs["contracts"][0]["payment_terms"] == "Monthly"
    assert persisted.baseline_inputs["invoice_reference_date"] == "2026-07-30"
    writeLogs.verify_finance_baseline_snapshot(
        persisted.model_dump(mode="json")
    )


def test_persist_finance_stage_forwards_baseline_to_database_payload(
    monkeypatch,
) -> None:
    session_id = 9302
    _seed_snapshot(session_id)
    captured: dict = {}

    def fake_upsert(id, **kwargs):
        captured["id"] = id
        captured.update(kwargs)
        return {"status": "upserted", "id": id}

    monkeypatch.setattr(writeLogs, "upsert_agent_logs_partial", fake_upsert)

    result = writeLogs.persist_agent_stage_log(
        session_id,
        "finance",
        {"ok": True},
        finance_data=_finance_data(),
    )

    assert result["id"] == session_id
    assert captured["financelogs"]["response"] == {"ok": True}
    assert "baseline_inputs" in captured["financelogs"]
    assert "baseline_metadata" in captured["financelogs"]


def test_pipeline_log_persistence_passes_finance_data_only_to_finance(
    monkeypatch,
) -> None:
    session_id = 9303
    _seed_snapshot(session_id)
    calls: list[tuple[str, dict | None]] = []

    monkeypatch.setattr(
        pipeline,
        "load_pipeline_context",
        lambda _session_id: SimpleNamespace(
            finance_pack={"finance": True},
            risk_pack={"risk": True},
            decision_pack=None,
        ),
    )

    def fake_persist(_session_id, stage, _output, *, finance_data=None):
        calls.append((stage, finance_data))

    monkeypatch.setattr(pipeline, "persist_agent_stage_log", fake_persist)
    data = _finance_data()

    pipeline._persist_available_stage_logs(session_id, finance_data=data)

    assert ("finance", data) in calls
    assert ("risk", None) in calls
