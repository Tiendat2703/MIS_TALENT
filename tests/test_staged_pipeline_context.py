from __future__ import annotations

from app.database import context_store
from tests.test_crisis_scenario_service import _context_record


def test_staged_context_routes_handoffs_without_database_writes(
    monkeypatch,
) -> None:
    baseline = _context_record()
    session_id = 901
    database_calls: list[object] = []
    monkeypatch.setattr(
        context_store,
        "query_db",
        lambda *args, **kwargs: database_calls.append((args, kwargs)) or [],
    )

    context_store.stage_pipeline_context(session_id, baseline.finance_pack)
    try:
        with context_store.activate_staged_pipeline_context(session_id):
            staged = context_store.load_pipeline_context(session_id)
            assert staged.finance_pack == baseline.finance_pack
            assert staged.risk_pack is None

            context_store.save_risk_pack(session_id, baseline.risk_pack)
            context_store.save_decision_pack(
                session_id,
                baseline.decision_pack,
                credit_profiles_override={},
            )
            raw = context_store.fetch_context_row(session_id)

        completed = context_store.get_staged_pipeline_context(session_id)
        assert completed.risk_pack == baseline.risk_pack
        assert completed.decision_pack == baseline.decision_pack
        assert raw is not None and raw["decision_pack"] is not None
        assert database_calls == []
    finally:
        context_store.discard_staged_pipeline_context(session_id)


def test_staged_context_is_not_visible_outside_activated_task(monkeypatch) -> None:
    baseline = _context_record()
    context_store.stage_pipeline_context(902, baseline.finance_pack)
    monkeypatch.setattr(context_store, "query_db", lambda *_args: [])
    try:
        assert context_store.fetch_context_row(902) is None
    finally:
        context_store.discard_staged_pipeline_context(902)
