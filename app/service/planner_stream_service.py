"""Run a Crisis confirm in the background and stream its trace live.

The synchronous ``/confirm`` endpoint stays as it is. This adds the pipeline's
own shape next to it: allocate an id, start a task, return immediately, and let
the client follow the run over SSE. That matters here because confirm spends
most of its wall clock inside a Planner LLM turn before the deterministic
engine starts, so the alternative is a blind spinner.

The stream key is the ``draft_id``: it exists before the run does (the
``scenario_id`` is only minted during execution) and never collides with the
numeric session ids the pipeline streams under.
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

from app.Agent.bus import event_bus
from app.service.crisis_trace_stream import crisis_trace_sink, event_bus_sink

_RUNS: dict[str, asyncio.Task] = {}

_TERMINAL_TYPES = {"crisis_finished", "crisis_error"}

# A confirm turn is LLM-bound, so silence is normal for a while. Poll in short
# slices instead of one long wait: that way a run whose task has died is noticed
# quickly rather than holding the client for minutes.
_POLL_SECONDS = 5.0
_MAX_SILENT_POLLS = 24  # two minutes of genuine silence before giving up


def is_run_active(draft_id: str) -> bool:
    task = _RUNS.get((draft_id or "").strip())
    return task is not None and not task.done()


def _is_terminal(event: dict[str, Any]) -> bool:
    return str(event.get("type")) in _TERMINAL_TYPES


_RELAY_STOP = object()


async def _relay_pipeline_events(
    queue: asyncio.Queue,
    source_session_id: int,
    target_run_id: str,
) -> None:
    """Forward the scenario's Risk/Decision agent events onto the crisis stream.

    Those stages are real agents and already emit full pipeline events, but
    under the baseline session id. A client cannot simply subscribe there: that
    session's own pipeline finished long ago, so its stream replays a stale run
    (making Finance look like it ran) and then closes on the terminal status
    before any scenario event arrives. Relaying keeps one live stream carrying
    only this run.
    """

    try:
        while True:
            event = await queue.get()
            if event is _RELAY_STOP:
                return
            if not isinstance(event, dict):
                continue
            await event_bus.emit(
                target_run_id,
                {"type": "pipeline_event", "source_session_id": source_session_id, "event": event},
            )
    finally:
        event_bus.unsubscribe(source_session_id, queue)


async def _stop_relay(
    queue: asyncio.Queue | None,
    task: asyncio.Task | None,
) -> None:
    """Let the last agent events drain, then retire the relay."""

    if queue is None or task is None:
        return
    await asyncio.sleep(0.05)
    queue.put_nowait(_RELAY_STOP)
    try:
        await asyncio.wait_for(task, timeout=2.0)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        task.cancel()


async def _resolve_baseline(draft_id: str) -> int | None:
    """Resolve the baseline up front so the relay can attach before work starts."""

    from app.service import planner_service

    try:
        draft = await planner_service.get_planner_draft(draft_id)
        return await asyncio.to_thread(
            planner_service.resolve_planner_baseline_session_id,
            draft.contract_id,
        )
    except Exception:  # noqa: BLE001 - confirm reports the real failure
        return None


async def _run_confirm(draft_id: str) -> None:
    from app.service import planner_service

    loop = asyncio.get_running_loop()
    sink = event_bus_sink(draft_id, loop)

    baseline_session_id = await _resolve_baseline(draft_id)
    relay_queue: asyncio.Queue | None = None
    relay_task: asyncio.Task | None = None
    if baseline_session_id is not None:
        # Subscribe before confirm starts so no scenario stage is missed.
        relay_queue = event_bus.subscribe(baseline_session_id)
        relay_task = asyncio.create_task(
            _relay_pipeline_events(relay_queue, baseline_session_id, draft_id),
            name=f"crisis-relay-{draft_id}",
        )

    await event_bus.emit(
        draft_id,
        {
            "type": "crisis_started",
            "agent": "Crisis_Engine",
            "status": "running",
            "task": "Xác nhận Crisis Card và chạy scenario",
            "baseline_session_id": baseline_session_id,
        },
    )
    try:
        with crisis_trace_sink(sink):
            result = await planner_service.confirm_planner_draft(
                draft_id,
                baseline_session_id=baseline_session_id,
            )
    except Exception as exc:  # noqa: BLE001 - surfaced to the client as an event
        await _stop_relay(relay_queue, relay_task)
        await event_bus.emit(
            draft_id,
            {
                "type": "crisis_error",
                "agent": "Crisis_Engine",
                "status": "error",
                "task": "Scenario dừng trước khi hoàn tất",
                "message": str(exc) or type(exc).__name__,
                "error_type": type(exc).__name__,
            },
        )
        return

    await _stop_relay(relay_queue, relay_task)
    await event_bus.emit(
        draft_id,
        {
            "type": "crisis_finished",
            "agent": "Crisis_Engine",
            "status": "done",
            "task": "Scenario hoàn tất",
            "scenario_id": result.scenario_id,
            "baseline_session_id": result.baseline_session_id,
            "graph_id": result.graph_id,
            "calculators_run": list(result.calculators_run),
        },
    )


def start_confirm_run(draft_id: str) -> dict[str, Any]:
    """Start (or re-attach to) the background confirm for one draft."""

    normalized = (draft_id or "").strip()
    if not normalized:
        raise ValueError("draft_id must not be empty")

    existing = _RUNS.get(normalized)
    if existing is not None and not existing.done():
        return {"draft_id": normalized, "status": "RUNNING", "started": False}

    # Drop the previous attempt's events so a retry streams only itself; the
    # catch-up replay would otherwise show both runs interleaved.
    event_bus.snapshots.pop(normalized, None)
    event_bus.seq_map.pop(normalized, None)

    task = asyncio.create_task(
        _run_confirm(normalized),
        name=f"crisis-confirm-{normalized}",
    )
    _RUNS[normalized] = task
    task.add_done_callback(lambda finished: _RUNS.pop(normalized, None))
    return {"draft_id": normalized, "status": "RUNNING", "started": True}


async def stream_confirm_events(draft_id: str) -> AsyncIterator[dict[str, Any]]:
    """Replay what already happened, then follow the run until it ends."""

    normalized = (draft_id or "").strip()
    if not normalized:
        raise ValueError("draft_id must not be empty")

    queue = event_bus.subscribe(normalized)
    try:
        snapshot = event_bus.get_snapshot(normalized)
        if snapshot is None:
            # A run whose log outlived the process can still be reopened: the
            # bus keeps every event on disk, it just does not load it on read.
            try:
                event_bus.restore_snapshot(normalized)
            except Exception:  # noqa: BLE001 - an unreadable log is not fatal
                pass
            snapshot = event_bus.get_snapshot(normalized) or {}
        replayed = 0
        for event in snapshot.get("events", []):
            replayed = max(replayed, int(event.get("seq") or 0))
            yield event
            if _is_terminal(event):
                return

        silent_polls = 0
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=_POLL_SECONDS)
            except asyncio.TimeoutError:
                # No task and nothing recorded means there is nothing to follow;
                # closing beats holding the client open on a run that is gone.
                if not is_run_active(normalized):
                    yield {
                        "type": "crisis_error",
                        "status": "error",
                        "message": (
                            "Không tìm thấy tiến trình đang chạy cho draft này. "
                            "Hãy xác nhận lại Crisis Card."
                        ),
                    }
                    return
                silent_polls += 1
                if silent_polls >= _MAX_SILENT_POLLS:
                    yield {
                        "type": "crisis_error",
                        "status": "error",
                        "message": "Scenario không phản hồi trong thời gian chờ.",
                    }
                    return
                # Keep the connection and any proxy in between alive.
                yield {"type": "heartbeat", "status": "running"}
                continue

            silent_polls = 0
            # The catch-up above may overlap with what the queue buffered.
            if int(event.get("seq") or 0) <= replayed:
                continue
            yield event
            if _is_terminal(event):
                return
    finally:
        event_bus.unsubscribe(normalized, queue)


__all__ = ["start_confirm_run", "stream_confirm_events"]
