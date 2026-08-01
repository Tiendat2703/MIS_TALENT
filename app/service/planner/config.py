"""Planner-only environment configuration."""

from __future__ import annotations

import os


def planner_timeout_seconds() -> float:
    try:
        timeout = float(os.getenv("PLANNER_TIMEOUT_SECONDS", "12"))
    except ValueError as exc:
        raise RuntimeError("PLANNER_TIMEOUT_SECONDS must be numeric") from exc
    if timeout <= 0:
        raise RuntimeError("PLANNER_TIMEOUT_SECONDS must be greater than zero")
    return timeout


def contract_catalog_ttl_seconds() -> float:
    try:
        ttl = float(os.getenv("PLANNER_CATALOG_TTL_SECONDS", "300"))
    except ValueError as exc:
        raise RuntimeError("PLANNER_CATALOG_TTL_SECONDS must be numeric") from exc
    if ttl < 0:
        raise RuntimeError("PLANNER_CATALOG_TTL_SECONDS cannot be negative")
    return ttl


def planner_candidate_top_k() -> int:
    try:
        top_k = int(os.getenv("PLANNER_CANDIDATE_TOP_K", "3"))
    except ValueError as exc:
        raise RuntimeError("PLANNER_CANDIDATE_TOP_K must be an integer") from exc
    if not 1 <= top_k <= 20:
        raise RuntimeError("PLANNER_CANDIDATE_TOP_K must be between 1 and 20")
    return top_k


def planner_pinned_baseline_session_id() -> int | None:
    """Return the pinned Finance baseline, or ``None`` to use the newest run.

    Confirm normally targets the latest completed pipeline context. Setting
    ``PLANNER_BASELINE_SESSION_ID`` pins one session instead, which is only
    useful for replaying a specific run.
    """

    raw = os.getenv("PLANNER_BASELINE_SESSION_ID", "").strip()
    if not raw:
        return None
    try:
        session_id = int(raw)
    except ValueError as exc:
        raise RuntimeError(
            "PLANNER_BASELINE_SESSION_ID must be an integer"
        ) from exc
    if session_id <= 0:
        raise RuntimeError(
            "PLANNER_BASELINE_SESSION_ID must be greater than zero"
        )
    return session_id


__all__ = [
    "contract_catalog_ttl_seconds",
    "planner_candidate_top_k",
    "planner_pinned_baseline_session_id",
    "planner_timeout_seconds",
]
