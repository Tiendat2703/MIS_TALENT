"""PostgreSQL persistence for Crisis Planner drafts and session items."""

from __future__ import annotations

from typing import Any

from psycopg2.extras import Json

from app.database.repository import query_db, transaction_cursor
from app.schema.plannerAgent import (
    CrisisDraft,
    CrisisPlannerOutput,
    PlannerContractBaseline,
)

_DRAFT_COLUMNS = """
    draft_id, contract_id, status, assistant_message, changes,
    missing_fields, requires_confirmation, baseline, version,
    created_at, updated_at
"""


class PlannerStoreNotFoundError(LookupError):
    pass


class PlannerStoreConflictError(RuntimeError):
    pass


def _row_to_draft(row: dict[str, Any]) -> CrisisDraft:
    baseline = PlannerContractBaseline.model_validate(row["baseline"])
    output = CrisisPlannerOutput(
        draft_id=str(row["draft_id"]),
        contract_id=str(row["contract_id"]),
        status=row["status"],
        assistant_message=row["assistant_message"],
        changes=row["changes"],
        missing_fields=row["missing_fields"],
        requires_confirmation=bool(row["requires_confirmation"]),
        input_source=baseline.input_source,
    )
    return CrisisDraft(
        output=output,
        baseline=baseline,
        version=int(row["version"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def create_draft_with_session_items(
    draft: CrisisDraft,
    items: list[dict[str, Any]],
) -> CrisisDraft:
    """Insert the initial draft and conversation on one transaction/connection."""

    output = draft.output
    with transaction_cursor() as cursor:
        cursor.execute(
            f"""
            INSERT INTO planner_private.draft (
                draft_id, contract_id, status, assistant_message, changes,
                missing_fields, requires_confirmation, baseline, version,
                created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {_DRAFT_COLUMNS}
            """,
            (
                output.draft_id,
                output.contract_id,
                output.status,
                output.assistant_message,
                Json(
                    [
                        change.model_dump(mode="json")
                        for change in output.changes
                    ]
                ),
                Json(output.missing_fields),
                output.requires_confirmation,
                Json(draft.baseline.model_dump(mode="json")),
                draft.version,
                draft.created_at,
                draft.updated_at,
            ),
        )
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("Planner draft insert did not return a row")
        if items:
            cursor.executemany(
                """
                INSERT INTO planner_private.message (draft_id, item)
                VALUES (%s, %s)
                """,
                [(output.draft_id, Json(item)) for item in items],
            )
    return _row_to_draft(dict(row))


def load_draft(draft_id: str) -> CrisisDraft:
    rows = query_db(
        f"""
        SELECT {_DRAFT_COLUMNS}
        FROM planner_private.draft
        WHERE draft_id = %s
        """,
        (draft_id,),
    )
    if not rows:
        raise PlannerStoreNotFoundError(draft_id)
    return _row_to_draft(rows[0])


def update_draft(
    output: CrisisPlannerOutput,
    *,
    expected_version: int,
    baseline: PlannerContractBaseline | None = None,
) -> CrisisDraft:
    rows = query_db(
        f"""
        UPDATE planner_private.draft
        SET status = %s,
            assistant_message = %s,
            changes = %s,
            missing_fields = %s,
            requires_confirmation = %s,
            baseline = COALESCE(%s, baseline),
            version = version + 1,
            updated_at = now()
        WHERE draft_id = %s
          AND version = %s
        RETURNING {_DRAFT_COLUMNS}
        """,
        (
            output.status,
            output.assistant_message,
            Json([change.model_dump(mode="json") for change in output.changes]),
            Json(output.missing_fields),
            output.requires_confirmation,
            (
                Json(baseline.model_dump(mode="json"))
                if baseline is not None
                else None
            ),
            output.draft_id,
            expected_version,
        ),
    )
    if rows:
        return _row_to_draft(rows[0])

    # Distinguish a stale concurrent update from a deleted draft for the API.
    try:
        load_draft(output.draft_id)
    except PlannerStoreNotFoundError:
        raise
    raise PlannerStoreConflictError(output.draft_id)


def delete_draft(draft_id: str) -> None:
    rows = query_db(
        """
        DELETE FROM planner_private.draft
        WHERE draft_id = %s
        RETURNING draft_id
        """,
        (draft_id,),
    )
    if not rows:
        raise PlannerStoreNotFoundError(draft_id)


def get_session_items(draft_id: str, *, limit: int | None) -> list[dict[str, Any]]:
    if limit is None:
        rows = query_db(
            """
            SELECT item
            FROM planner_private.message
            WHERE draft_id = %s
            ORDER BY message_id
            """,
            (draft_id,),
        ) or []
    else:
        if limit <= 0:
            return []
        rows = query_db(
            """
            SELECT item
            FROM (
                SELECT message_id, item
                FROM planner_private.message
                WHERE draft_id = %s
                ORDER BY message_id DESC
                LIMIT %s
            ) AS recent
            ORDER BY message_id
            """,
            (draft_id, limit),
        ) or []
    return [dict(row["item"]) for row in rows]


def add_session_items(
    draft_id: str,
    items: list[dict[str, Any]],
    *,
    max_items: int = 12,
) -> None:
    if not items:
        return
    if max_items <= 0:
        raise ValueError("max_items must be greater than zero")
    with transaction_cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO planner_private.message (draft_id, item)
            VALUES (%s, %s)
            """,
            [(draft_id, Json(item)) for item in items],
        )
        cursor.execute(
            """
            DELETE FROM planner_private.message
            WHERE draft_id = %s
              AND message_id NOT IN (
                  SELECT message_id
                  FROM planner_private.message
                  WHERE draft_id = %s
                  ORDER BY message_id DESC
                  LIMIT %s
              )
            """,
            (draft_id, draft_id, max_items),
        )


def pop_session_item(draft_id: str) -> dict[str, Any] | None:
    rows = query_db(
        """
        DELETE FROM planner_private.message
        WHERE message_id = (
            SELECT message_id
            FROM planner_private.message
            WHERE draft_id = %s
            ORDER BY message_id DESC
            LIMIT 1
        )
        RETURNING item
        """,
        (draft_id,),
    )
    if not rows:
        return None
    return dict(rows[0]["item"])


def clear_session(draft_id: str) -> None:
    query_db(
        "DELETE FROM planner_private.message WHERE draft_id = %s",
        (draft_id,),
    )


__all__ = [
    "PlannerStoreConflictError",
    "PlannerStoreNotFoundError",
    "add_session_items",
    "clear_session",
    "create_draft_with_session_items",
    "delete_draft",
    "get_session_items",
    "load_draft",
    "pop_session_item",
    "update_draft",
]
