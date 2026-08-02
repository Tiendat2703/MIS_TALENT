"""A finished run's stream must say it is finished.

``stream_run_events`` closes as soon as the run reaches a terminal status. To a
client that is indistinguishable from a dropped connection, so the Agent monitor
reconnected after 1.5s, received the full history again, and replayed it into
``setActiveAgent``/``setSelected`` — the page cycled through the whole run once
per reconnect, forever. The stream now ends with an explicit ``stream_closed``.
"""

from __future__ import annotations

import asyncio

import pytest

from app.Agent.bus import event_bus
from app.service import pipeline_service


RUN_ID = 909_112


async def _drain(session_id: int, *, timeout: float = 5.0) -> list[dict]:
    async def collect() -> list[dict]:
        return [event async for event in pipeline_service.stream_run_events(session_id)]

    return await asyncio.wait_for(collect(), timeout=timeout)


@pytest.fixture
def terminal_run(monkeypatch):
    """A snapshot whose status is terminal, as a failed approval leaves behind."""
    snapshot = {
        "status": "error",
        "events": [
            {"seq": 1, "type": "run_started", "run_id": str(RUN_ID), "status": "running"},
            {"seq": 2, "type": "decision_update_rejected", "run_id": str(RUN_ID), "status": "error"},
        ],
    }
    monkeypatch.setattr(event_bus, "get_snapshot", lambda session_id: snapshot)
    monkeypatch.setattr(event_bus, "restore_snapshot", lambda session_id: snapshot)
    return snapshot


def test_terminal_run_ends_with_stream_closed(terminal_run):
    events = asyncio.run(_drain(RUN_ID))
    assert events[-1] == {
        "type": "stream_closed",
        "run_id": str(RUN_ID),
        "status": "error",
    }


def test_history_is_still_delivered_before_the_marker(terminal_run):
    """The marker must not cost the client the run it came to read."""
    events = asyncio.run(_drain(RUN_ID))
    assert [event.get("type") for event in events] == [
        "run_started",
        "decision_update_rejected",
        "stream_closed",
    ]


def test_a_rejected_decision_counts_as_terminal(terminal_run):
    """The failing case: no run_error is emitted, only decision_update_rejected."""
    events = asyncio.run(_drain(RUN_ID))
    assert not any(event.get("type") == "run_error" for event in events)
    assert events[-1]["status"] == "error"


def test_marker_reports_a_clean_finish_as_such(monkeypatch):
    snapshot = {
        "status": "completed",
        "events": [{"seq": 1, "type": "run_finished", "run_id": str(RUN_ID), "status": "done"}],
    }
    monkeypatch.setattr(event_bus, "get_snapshot", lambda session_id: snapshot)
    monkeypatch.setattr(event_bus, "restore_snapshot", lambda session_id: snapshot)

    events = asyncio.run(_drain(RUN_ID))
    assert events[-1]["status"] == "completed"


def test_a_live_run_is_not_closed(monkeypatch):
    """A run still in review must keep streaming; that is the founder-gate window."""
    snapshot = {
        "status": "review",
        "events": [{"seq": 1, "type": "run_review", "run_id": str(RUN_ID), "status": "review"}],
    }
    monkeypatch.setattr(event_bus, "get_snapshot", lambda session_id: snapshot)
    monkeypatch.setattr(event_bus, "restore_snapshot", lambda session_id: snapshot)
    monkeypatch.setattr(pipeline_service, "_run_status", lambda session_id: "review")

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(_drain(RUN_ID, timeout=0.5))
