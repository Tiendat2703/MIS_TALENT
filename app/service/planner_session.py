"""Agents SDK session implementation backed by Supabase Postgres."""

from __future__ import annotations

import asyncio
from typing import Any

from agents.memory import SessionSettings

from app.database import planner_store


class SupabasePlannerSession:
    """Persist the latest Planner conversation items under one draft ID."""

    def __init__(self, session_id: str, *, limit: int = 12):
        self.session_id = session_id
        self._limit = limit
        self.session_settings = SessionSettings(limit=self._limit)

    async def get_items(self, limit: int | None = None) -> list[dict[str, Any]]:
        resolved_limit = (
            limit if limit is not None else self.session_settings.limit
        )
        return await asyncio.to_thread(
            planner_store.get_session_items,
            self.session_id,
            limit=resolved_limit,
        )

    async def add_items(self, items: list[dict[str, Any]]) -> None:
        await asyncio.to_thread(
            planner_store.add_session_items,
            self.session_id,
            items,
            max_items=self._limit,
        )

    async def pop_item(self) -> dict[str, Any] | None:
        return await asyncio.to_thread(
            planner_store.pop_session_item,
            self.session_id,
        )

    async def clear_session(self) -> None:
        await asyncio.to_thread(planner_store.clear_session, self.session_id)


__all__ = ["SupabasePlannerSession"]
