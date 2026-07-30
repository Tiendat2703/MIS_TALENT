from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.database import planner_store
from app.schema.plannerAgent import (
    CrisisChange,
    CrisisDraft,
    CrisisPlannerOutput,
    PlannerContractBaseline,
    PlannerOrderBaseline,
)
from app.service import planner_execution_service
from app.tools.writeLogs import build_finance_baseline_snapshot


def _source_data() -> dict:
    return {
        "contracts": [{
            "contract_id": "CON-005",
            "end_date": "2026-12-31",
            "status": "ACTIVE",
        }],
        "orders": [{
            "order_id": "ORD-007",
            "contract_id": "CON-005",
            "order_date": "2026-07-01",
            "due_date": "2026-09-15",
            "status": "In progress",
            "order_revenue": 800_000_000,
            "estimated_cost": 568_000_000,
        }],
        "invoices": [],
        "bank_txn": [],
        "cashflow": [{
            "month": "2026-09",
            "expected_cash_in": 500_000_000,
            "expected_cash_out": 300_000_000,
            "direct_cost": 150_000_000,
            "opex": 90_000_000,
            "cash_reserve_minimum": 550_000_000,
            "projected_closing_cash": 250_000_000,
        }],
        "customers": [],
        "services": [],
        "profile": {"target_gross_margin": 0.28},
        "source": "database",
        "scenario": None,
    }


def _draft() -> CrisisDraft:
    now = datetime.now(UTC)
    return CrisisDraft(
        output=CrisisPlannerOutput(
            draft_id="draft-001",
            contract_id="CON-005",
            status="CONFIRMED",
            assistant_message="Confirmed",
            changes=[
                CrisisChange(
                    change_id="change-1",
                    category="deadline",
                    operation="DELAY_BY",
                    value=10,
                    unit="DAYS",
                    scope="REMAINING_ORDERS",
                    source_text="Delay remaining work by 10 days",
                    confidence=0.99,
                )
            ],
        ),
        baseline=PlannerContractBaseline(
            contract_id="CON-005",
            end_date="2026-12-31",
            orders=[
                PlannerOrderBaseline(
                    order_id="ORD-007",
                    due_date="2026-09-15",
                    status="In progress",
                    estimated_cost=568_000_000,
                )
            ],
        ),
        version=4,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_execute_creates_snapshot_audit_and_starts_validated_pipeline(
    monkeypatch,
) -> None:
    source = _source_data()
    snapshot = build_finance_baseline_snapshot(source)
    saved: dict = {}
    audit_updates: list[dict] = []

    monkeypatch.setattr(planner_store, "load_draft", lambda _draft_id: _draft())
    monkeypatch.setattr(
        planner_execution_service,
        "load_pipeline_context",
        lambda _session_id: SimpleNamespace(
            finance_pack=SimpleNamespace(
                contract_ids=["CON-005"],
                baseline_inputs=snapshot["baseline_inputs"],
                baseline_metadata=snapshot["baseline_metadata"],
            )
        ),
    )
    monkeypatch.setattr(
        planner_execution_service,
        "load_all",
        lambda: source,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "_load_existing",
        lambda _scenario_id: None,
    )

    def save(**kwargs):
        saved.update(kwargs)
        return kwargs

    async def start(**kwargs):
        saved["pipeline"] = kwargs
        return {"session_id": 901, "status": "running"}

    def update(scenario_id, **kwargs):
        audit_updates.append({"scenario_id": scenario_id, **kwargs})

    monkeypatch.setattr(
        planner_execution_service,
        "save_crisis_scenario",
        save,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "start_validated_pipeline_run",
        start,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "update_scenario_execution",
        update,
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
        reference_date=date(2026, 7, 30),
    )

    assert result.after_session_id == 901
    assert result.status == "RUNNING"
    assert saved["audit_rows"][0]["target_column"] == "due_date"
    assert saved["result_payload"]["scenario_inputs"]["orders"][0][
        "due_date"
    ] == "2026-09-25"
    assert saved["pipeline"] == {
        "existing_contract_id": "CON-005",
        "scenario": result.scenario_id,
        "reference_date": date(2026, 7, 30),
    }
    assert audit_updates == [{
        "scenario_id": result.scenario_id,
        "status": "RUNNING",
        "after_session_id": 901,
    }]


@pytest.mark.asyncio
async def test_execute_is_idempotent_after_pipeline_was_started(monkeypatch) -> None:
    source = _source_data()
    snapshot = build_finance_baseline_snapshot(source)
    monkeypatch.setattr(planner_store, "load_draft", lambda _draft_id: _draft())
    monkeypatch.setattr(
        planner_execution_service,
        "load_pipeline_context",
        lambda _session_id: SimpleNamespace(
            finance_pack=SimpleNamespace(
                contract_ids=["CON-005"],
                baseline_inputs=snapshot["baseline_inputs"],
                baseline_metadata=snapshot["baseline_metadata"],
            )
        ),
    )
    monkeypatch.setattr(
        planner_execution_service,
        "_load_existing",
        lambda scenario_id: {"scenario_id": scenario_id},
    )
    monkeypatch.setattr(
        planner_execution_service,
        "list_change_audits",
        lambda _scenario_id: [{
            "after_session_id": 901,
            "execution_status": "COMPLETE",
        }],
    )

    async def must_not_start(**_kwargs):
        raise AssertionError("idempotent execution must not start another run")

    monkeypatch.setattr(
        planner_execution_service,
        "start_validated_pipeline_run",
        must_not_start,
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
        reference_date=date(2026, 7, 30),
    )

    assert result.after_session_id == 901
    assert result.status == "COMPLETE"
