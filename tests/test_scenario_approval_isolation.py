"""A Crisis scenario must not overwrite its baseline's approval state.

A scenario reuses its baseline session id on purpose, so Risk and Decision can
run against the staged packs and write back to the same context row. The HITL
store, however, is keyed by run id alone and lives in a file per run. Without a
scope the scenario's Decision Batch lands in the baseline's approval state, and
approving the real contract afterwards fails forever: the continuation guard
compares the agent's output against the scenario batch and reports
``Agent modified immutable field <contract>.portfolio_transaction_approval``
while the bank precheck has already fired.
"""

from __future__ import annotations

import asyncio

import pytest

from app.Agent import state_store
from app.Agent.hooks import AppContext


SCENARIO_ID = "CRISIS-PLN-TEST0001"


@pytest.fixture
def isolated_state_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(state_store, "PENDING_STATE_DIR", tmp_path)
    return tmp_path


def _context(run_id: int) -> AppContext:
    return AppContext(
        document_id=f"BATCH-{run_id}",
        original_input="{}",
        run_id=run_id,
        contract_id="CON-005",
        contract_ids=["CON-005"],
    )


def test_scope_gives_the_scenario_its_own_state_file(isolated_state_dir):
    async def scenario() -> None:
        await state_store.initialize_approval_state(
            112, _context(112), "baseline", metadata={"mode": "PIPELINE"}
        )
        with state_store.scenario_approval_scope(SCENARIO_ID):
            await state_store.initialize_approval_state(
                112, _context(112), "scenario", metadata={"mode": "CRISIS_SCENARIO"}
            )

    asyncio.run(scenario())

    names = {path.name for path in isolated_state_dir.glob("*.json")}
    assert names == {"112.json", f"112@{SCENARIO_ID}.json"}


def test_baseline_state_survives_a_scenario_run(isolated_state_dir):
    """The regression itself: the baseline must keep its own mode and batch."""

    async def scenario() -> dict:
        await state_store.initialize_approval_state(
            112, _context(112), "baseline", metadata={"mode": "PIPELINE"}
        )
        with state_store.scenario_approval_scope(SCENARIO_ID):
            await state_store.initialize_approval_state(
                112, _context(112), "scenario", metadata={"mode": "CRISIS_SCENARIO"}
            )
        return await state_store.get_approval_state(112)

    baseline = asyncio.run(scenario())
    assert baseline["metadata"]["mode"] == "PIPELINE"
    assert baseline["user_input"] == "baseline"


def test_scope_is_released_even_when_the_scenario_fails(isolated_state_dir):
    async def scenario() -> None:
        await state_store.initialize_approval_state(
            112, _context(112), "baseline", metadata={"mode": "PIPELINE"}
        )
        with pytest.raises(RuntimeError):
            with state_store.scenario_approval_scope(SCENARIO_ID):
                raise RuntimeError("downstream pipeline blew up")

    asyncio.run(scenario())
    assert state_store.active_scenario_approval_scope() is None


def test_scope_reaches_worker_threads():
    """Decision tools run through ``asyncio.to_thread``; the scope must follow."""

    async def scenario() -> str | None:
        with state_store.scenario_approval_scope(SCENARIO_ID):
            return await asyncio.to_thread(state_store.active_scenario_approval_scope)

    assert asyncio.run(scenario()) == SCENARIO_ID


def test_decision_log_never_stores_a_scenario_snapshot(monkeypatch):
    """The log row is keyed by session id, which the scenario shares."""
    from app.tools import writeLogs

    monkeypatch.setattr(
        writeLogs, "build_agent_log_payload", lambda *a, **k: {"stage": "decision"}
    )
    monkeypatch.setattr(
        state_store, "read_approval_state_snapshot", lambda run_id: {"leaked": True}
    )
    captured: dict = {}
    monkeypatch.setattr(
        writeLogs,
        "upsert_agent_logs_partial",
        lambda session_id, **kw: captured.update(kw) or kw,
    )

    with state_store.scenario_approval_scope(SCENARIO_ID):
        scenario_payload = writeLogs.persist_agent_stage_log(
            112, "decision", object()
        )
    assert scenario_payload == {"stage": "decision"}
    assert "decisionlog" not in captured

    writeLogs.persist_agent_stage_log(112, "decision", object())
    assert captured["decisionlog"]["approval_state"] == {"leaked": True}


def test_scenario_state_is_discarded_after_the_run(isolated_state_dir):
    """Nothing can address the scenario file once the scope exits, so it must go."""

    async def scenario() -> None:
        with state_store.scenario_approval_scope(SCENARIO_ID):
            await state_store.initialize_approval_state(
                112, _context(112), "scenario", metadata={"mode": "CRISIS_SCENARIO"}
            )

    asyncio.run(scenario())
    assert (isolated_state_dir / f"112@{SCENARIO_ID}.json").exists()

    state_store.discard_scenario_approval_state(112, SCENARIO_ID)
    assert not list(isolated_state_dir.glob("*.json"))
    assert not list(isolated_state_dir.glob(".*.lock"))


def test_discarding_a_scenario_never_touches_the_baseline(isolated_state_dir):
    async def scenario() -> None:
        await state_store.initialize_approval_state(
            112, _context(112), "baseline", metadata={"mode": "PIPELINE"}
        )
        with state_store.scenario_approval_scope(SCENARIO_ID):
            await state_store.initialize_approval_state(
                112, _context(112), "scenario", metadata={"mode": "CRISIS_SCENARIO"}
            )

    asyncio.run(scenario())
    state_store.discard_scenario_approval_state(112, SCENARIO_ID)
    assert {path.name for path in isolated_state_dir.glob("*.json")} == {"112.json"}


def test_discarding_an_absent_scenario_is_a_noop(isolated_state_dir):
    """It runs in a ``finally`` that may fire before the file was ever written."""
    state_store.discard_scenario_approval_state(112, SCENARIO_ID)
