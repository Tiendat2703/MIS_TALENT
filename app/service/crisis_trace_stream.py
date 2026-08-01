"""Publish Crisis trace steps while the run is still happening.

``create_crisis_batch_scenario`` records every stage into a list and returns it
at the end, which is fine for the durable envelope but means a caller can only
show the log once everything is over. The confirm path also spends most of its
wall clock inside a Planner LLM turn before the engine even starts, so waiting
for the whole call leaves the user staring at a spinner.

A context-local sink lets the trace be observed as it is written without
threading a callback through every service function. ``contextvars`` propagate
across ``await`` and into ``asyncio.to_thread``, so one sink installed around
the confirm coroutine reaches the synchronous engine running in a worker
thread, and stays isolated per task when runs overlap.
"""

from __future__ import annotations

import asyncio
import contextvars
from contextlib import contextmanager
from typing import Any, Callable, Iterator

TraceSink = Callable[[dict[str, Any]], None]

_TRACE_SINK: contextvars.ContextVar[TraceSink | None] = contextvars.ContextVar(
    "crisis_trace_sink",
    default=None,
)


def publish_step(step: dict[str, Any]) -> None:
    """Hand one recorded step to the active sink, if any.

    Observation must never break the run it is observing, so a failing sink is
    swallowed: the durable envelope is still written either way.
    """

    sink = _TRACE_SINK.get()
    if sink is None:
        return
    try:
        sink(step)
    except Exception:  # noqa: BLE001 - a broken stream must not fail the run
        pass


@contextmanager
def crisis_trace_sink(sink: TraceSink) -> Iterator[None]:
    token = _TRACE_SINK.set(sink)
    try:
        yield
    finally:
        _TRACE_SINK.reset(token)


def event_bus_sink(
    run_id: str,
    loop: asyncio.AbstractEventLoop,
) -> TraceSink:
    """Forward steps onto the async event bus from any thread.

    The engine is synchronous and runs under ``asyncio.to_thread``, so emitting
    has to be scheduled back onto the loop that owns the subscribers.
    """

    from app.Agent.bus import event_bus

    def _sink(step: dict[str, Any]) -> None:
        payload = {
            "type": "crisis_step",
            "agent": "Crisis_Engine",
            "status": "running",
            **step,
        }
        asyncio.run_coroutine_threadsafe(event_bus.emit(run_id, payload), loop)

    return _sink


__all__ = ["crisis_trace_sink", "event_bus_sink", "publish_step"]
