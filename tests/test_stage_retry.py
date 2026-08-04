"""One transient model error must not end a Crisis Card run.

The Validator's rework loop re-runs a stage whose *output* it judged wrong.
Nothing re-ran a stage that *crashed*, so session 126 died outright when Risk
raised once — with the Crisis Card already entered and the judges watching.
Every stage is safe to repeat: Risk recomputes and overwrites its pack, and
Decision's approval requests are deduplicated by fingerprint.
"""

from __future__ import annotations

import asyncio

import pytest

from app.Agent import validated_pipeline
from app.Agent.bus import event_bus


@pytest.fixture(autouse=True)
def _silence_bus(monkeypatch):
    """Keep the retry event out of the shared snapshot store during tests."""
    emitted: list[dict] = []

    async def capture(_run_id, payload):
        emitted.append(payload)

    monkeypatch.setattr(event_bus, "emit", capture)
    return emitted


def _run(coro):
    return asyncio.run(coro)


def test_a_stage_that_raises_once_is_retried_and_succeeds(_silence_bus):
    calls: list[int] = []

    async def flaky(attempt, feedback):
        calls.append(attempt)
        if len(calls) == 1:
            raise RuntimeError("transient model hiccup")
        return "risk-pack"

    result = _run(
        validated_pipeline._run_stage_once_with_retry(1, "risk", flaky, 1, [])
    )

    assert result == "risk-pack"
    assert len(calls) == 2
    retries = [item for item in _silence_bus if item["type"] == "stage_retry"]
    assert len(retries) == 1
    assert "transient model hiccup" in retries[0]["data"]["error"]


def test_a_stage_that_never_recovers_still_reports_its_own_error(_silence_bus):
    """A real data fault must surface, not hide behind an endless retry."""
    calls: list[int] = []

    async def broken(attempt, feedback):
        calls.append(attempt)
        raise ValueError("RiskBatchPack is missing for session_id=1")

    with pytest.raises(ValueError, match="RiskBatchPack is missing"):
        _run(
            validated_pipeline._run_stage_once_with_retry(1, "risk", broken, 1, [])
        )

    # Exactly one retry: the second failure is the answer, not a third attempt.
    assert len(calls) == 2


def test_a_healthy_stage_runs_exactly_once(_silence_bus):
    calls: list[int] = []

    async def healthy(attempt, feedback):
        calls.append(attempt)
        return "decision-batch"

    assert _run(
        validated_pipeline._run_stage_once_with_retry(7, "decision", healthy, 1, [])
    ) == "decision-batch"
    assert calls == [1]
    assert [item for item in _silence_bus if item["type"] == "stage_retry"] == []


def test_cancellation_is_never_retried(_silence_bus):
    """A cancelled run is a decision to stop, not a fault to paper over."""
    calls: list[int] = []

    async def cancelled(attempt, feedback):
        calls.append(attempt)
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        _run(
            validated_pipeline._run_stage_once_with_retry(
                1, "finance", cancelled, 1, []
            )
        )
    assert calls == [1]


def test_the_retry_passes_the_same_attempt_and_feedback(_silence_bus):
    """A rework attempt must retry as itself, not restart as attempt 1."""
    seen: list[tuple[int, tuple]] = []

    async def flaky(attempt, feedback):
        seen.append((attempt, tuple(feedback)))
        if len(seen) == 1:
            raise RuntimeError("hiccup")
        return "ok"

    _run(
        validated_pipeline._run_stage_once_with_retry(
            1, "decision", flaky, 3, ["ticket-a"]
        )
    )
    assert seen == [(3, ("ticket-a",)), (3, ("ticket-a",))]
