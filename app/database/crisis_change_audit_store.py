"""Read and update field-level Planner crisis audit rows."""

from __future__ import annotations

from typing import Any

from app.database.repository import query_db


def list_change_audits(scenario_id: str) -> list[dict[str, Any]]:
    normalized = scenario_id.strip()
    if not normalized:
        raise ValueError("scenario_id must not be empty")
    return query_db(
        """
        SELECT audit_id, scenario_id, draft_id, baseline_session_id,
               after_session_id, contract_id, change_id, crisis_field,
               business_field, target_table, target_record_id, target_column,
               operation, unit, requested_value, before_value, after_value,
               source_text, parse_confidence, baseline_hash, execution_status,
               error_message, created_at, updated_at
        FROM planner_private.crisis_change_audit
        WHERE scenario_id = %s
        ORDER BY audit_id
        """,
        (normalized,),
    ) or []


def update_scenario_execution(
    scenario_id: str,
    *,
    status: str,
    after_session_id: int | None = None,
    error_message: str | None = None,
) -> None:
    normalized_status = status.strip().upper()
    if normalized_status not in {"RUNNING", "COMPLETE", "FAILED"}:
        raise ValueError("status must be RUNNING, COMPLETE, or FAILED")
    rows = query_db(
        """
        UPDATE planner_private.crisis_change_audit
        SET execution_status = %s,
            after_session_id = COALESCE(%s, after_session_id),
            error_message = %s,
            updated_at = now()
        WHERE scenario_id = %s
        RETURNING audit_id
        """,
        (
            normalized_status,
            after_session_id,
            error_message,
            scenario_id.strip(),
        ),
    )
    if not rows:
        raise LookupError(f"Crisis audit not found: {scenario_id}")


__all__ = ["list_change_audits", "update_scenario_execution"]
