"""Store Finance Crisis comparisons in ``public.context."FinanceChange"``."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel
from psycopg2.extras import Json

from app.database.repository import query_db, transaction_cursor
from app.schema.decisionAgent import DecisionBatchOutput
from app.schema.handoff_packs import FinanceBatchPack, RiskBatchPack


FINANCE_CHANGE_SCHEMA_VERSION = "finance-change-v1"
FINANCE_PACK_SCHEMA_NAME = "FinanceBatchPack"


def _json_default(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, Enum):
        return value.value
    return str(value)


def _json_safe(value: Any) -> Any:
    return json.loads(
        json.dumps(value, ensure_ascii=False, default=_json_default)
    )


def _required_text(value: Any, field: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field} must not be empty")
    return normalized


def _positive_session_id(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("baseline_session_id must be positive")
    try:
        normalized = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("baseline_session_id must be positive") from exc
    if normalized <= 0:
        raise ValueError("baseline_session_id must be positive")
    return normalized


def _empty_document() -> dict[str, Any]:
    return {
        "schema_version": FINANCE_CHANGE_SCHEMA_VERSION,
        "latest_scenario_id": None,
        "scenarios": [],
    }


def _parse_document(value: Any) -> dict[str, Any]:
    """Normalize current and legacy text JSON without silently losing data."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return _empty_document()
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(
                'context."FinanceChange" contains invalid JSON text'
            ) from exc

    if isinstance(value, list):
        document = {
            **_empty_document(),
            "scenarios": value,
        }
    elif isinstance(value, dict) and isinstance(value.get("scenarios"), list):
        document = dict(value)
        version = document.get("schema_version")
        if version not in (None, FINANCE_CHANGE_SCHEMA_VERSION):
            raise ValueError(
                f"Unsupported FinanceChange schema version: {version!r}"
            )
        document["schema_version"] = FINANCE_CHANGE_SCHEMA_VERSION
    elif isinstance(value, dict) and value.get("scenario_id"):
        # Compatibility with a manually stored single-scenario object.
        document = {
            **_empty_document(),
            "latest_scenario_id": value["scenario_id"],
            "scenarios": [value],
        }
    else:
        raise ValueError(
            'context."FinanceChange" must contain a scenario object or history'
        )

    scenarios = document["scenarios"]
    if not all(
        isinstance(item, dict) and str(item.get("scenario_id") or "").strip()
        for item in scenarios
    ):
        raise ValueError("FinanceChange scenarios must have scenario_id")
    scenario_ids = [str(item["scenario_id"]) for item in scenarios]
    if len(scenario_ids) != len(set(scenario_ids)):
        raise ValueError("FinanceChange contains duplicate scenario_id values")
    if scenarios and not document.get("latest_scenario_id"):
        document["latest_scenario_id"] = scenario_ids[-1]
    return document


def _created_at(result_payload: Any) -> str:
    payload = _json_safe(result_payload)
    if isinstance(payload, dict) and payload.get("created_at"):
        return str(payload["created_at"])
    return datetime.now(UTC).isoformat()


def _normalized_finance_pack(result_payload: Any) -> dict[str, Any] | None:
    """Extract the canonical Finance handoff, if this is a new scenario.

    ``result_payload`` remains the complete crisis execution audit.  The pack
    is also stored as a first-class field so consumers can load a scenario with
    exactly the same schema as ``public.context.finance_pack``.
    """

    payload = _json_safe(result_payload)
    if not isinstance(payload, dict):
        return None
    raw_pack = payload.get("finance_pack")
    if not isinstance(raw_pack, dict):
        return None
    return FinanceBatchPack.model_validate(raw_pack).model_dump(mode="json")


def save_crisis_scenario(
    *,
    scenario_id: str,
    baseline_session_id: int,
    graph_id: str,
    request_payload: Any,
    result_payload: Any,
    status: str = "COMPLETE",
    audit_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Append one immutable comparison to the baseline context row.

    The context's baseline ``finance_pack`` remains unchanged. Scenario inputs
    live only inside the Finance pack stored in ``FinanceChange``.
    """

    normalized_scenario_id = _required_text(scenario_id, "scenario_id")
    normalized_graph_id = _required_text(graph_id, "graph_id")
    normalized_status = _required_text(status, "status").upper()
    normalized_session_id = _positive_session_id(baseline_session_id)
    safe_result = _json_safe(result_payload)
    normalized_finance_pack = _normalized_finance_pack(safe_result)
    if normalized_finance_pack is not None:
        changed_path = "finance_pack.baseline_inputs"
    elif isinstance(safe_result, dict) and "scenario_inputs" in safe_result:
        changed_path = "result_payload.scenario_inputs"
    else:
        changed_path = "result_payload.finance_result.scenario_inputs"
    entry = {
        "scenario_id": normalized_scenario_id,
        "baseline_session_id": normalized_session_id,
        "graph_id": normalized_graph_id,
        "status": normalized_status,
        "created_at": _created_at(result_payload),
        "comparison": {
            "baseline_path": "public.context.finance_pack.baseline_inputs",
            "changed_path": changed_path,
        },
        "request_payload": _json_safe(request_payload),
        "result_payload": safe_result,
    }
    if normalized_finance_pack is not None:
        entry.update({
            # First-class canonical handoff. It is deliberately not written to
            # ``context.finance_pack`` because that field remains the immutable
            # baseline used by all future comparisons.
            "finance_pack_schema": FINANCE_PACK_SCHEMA_NAME,
            "finance_pack": normalized_finance_pack,
        })

    with transaction_cursor() as cursor:
        cursor.execute(
            """
            SELECT "FinanceChange" AS finance_change
            FROM public.context
            WHERE session_id = %s
            FOR UPDATE
            """,
            (normalized_session_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise LookupError(
                "Pipeline context not found: "
                f"session_id={normalized_session_id}"
            )
        document = _parse_document(row.get("finance_change"))
        if any(
            item["scenario_id"] == normalized_scenario_id
            for item in document["scenarios"]
        ):
            raise ValueError(
                f"Crisis scenario already exists: {normalized_scenario_id}"
            )

        document["scenarios"].append(entry)
        document["latest_scenario_id"] = normalized_scenario_id
        serialized = json.dumps(
            document,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        cursor.execute(
            """
            UPDATE public.context
            SET "FinanceChange" = %s
            WHERE session_id = %s
            RETURNING session_id
            """,
            (serialized, normalized_session_id),
        )
        updated = cursor.fetchone()
        if updated is None:
            raise RuntimeError("FinanceChange update returned no row")
        if audit_rows:
            cursor.executemany(
                """
                INSERT INTO planner_private.crisis_change_audit (
                    scenario_id, draft_id, baseline_session_id, contract_id,
                    change_id, crisis_field, business_field, target_table,
                    target_record_id, target_column, operation, unit,
                    requested_value, before_value, after_value, source_text,
                    parse_confidence, baseline_hash, execution_status
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, 'RUNNING'
                )
                """,
                [
                    (
                        normalized_scenario_id,
                        row["draft_id"],
                        normalized_session_id,
                        row["contract_id"],
                        row["change_id"],
                        row["crisis_field"],
                        row["business_field"],
                        row["target_table"],
                        row["target_record_id"],
                        row["target_column"],
                        row["operation"],
                        row.get("unit"),
                        Json(_json_safe(row.get("requested_value"))),
                        Json(_json_safe(row.get("before_value"))),
                        Json(_json_safe(row.get("after_value"))),
                        row["source_text"],
                        row["parse_confidence"],
                        row["baseline_hash"],
                    )
                    for row in audit_rows
                ],
            )
    return entry


def _scenario_entry(
    document: dict[str, Any],
    scenario_id: str,
) -> dict[str, Any]:
    matches = [
        item
        for item in document["scenarios"]
        if item["scenario_id"] == scenario_id
    ]
    if not matches:
        raise LookupError(f"Crisis scenario not found: {scenario_id}")
    if len(matches) > 1:
        raise RuntimeError(f"Duplicate Crisis scenario: {scenario_id}")
    return matches[0]


def _serialize_document(document: dict[str, Any]) -> str:
    return json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def commit_crisis_pipeline_context(
    *,
    scenario_id: str,
    baseline_session_id: int,
    scenario_session_id: int,
    finance_pack: FinanceBatchPack,
    risk_pack: RiskBatchPack,
    decision_pack: DecisionBatchOutput,
    pending_approval_count: int = 0,
    validation_reports: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Persist all three packs and the FinanceChange link in one transaction."""

    normalized_scenario_id = _required_text(scenario_id, "scenario_id")
    baseline_id = _positive_session_id(baseline_session_id)
    downstream_id = _positive_session_id(scenario_session_id)
    if baseline_id == downstream_id:
        raise ValueError("scenario_session_id must differ from baseline_session_id")
    if risk_pack.contract_ids != finance_pack.contract_ids:
        raise ValueError("RiskBatchPack contracts do not match FinanceBatchPack")
    returned_ids = [item.contract_id for item in decision_pack.decisions]
    if returned_ids != finance_pack.contract_ids:
        raise ValueError("DecisionPack contracts do not match FinanceBatchPack")

    with transaction_cursor() as cursor:
        cursor.execute(
            """
            SELECT "FinanceChange" AS finance_change
            FROM public.context
            WHERE session_id = %s
            FOR UPDATE
            """,
            (baseline_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise LookupError(
                f"Pipeline context not found: session_id={baseline_id}"
            )
        document = _parse_document(row.get("finance_change"))
        entry = _scenario_entry(document, normalized_scenario_id)
        existing = entry.get("downstream")
        if isinstance(existing, dict) and existing.get("status") == "COMPLETE":
            if int(existing.get("session_id") or 0) != downstream_id:
                raise ValueError(
                    "Crisis scenario is already linked to another pipeline session"
                )
            return deepcopy(entry)

        cursor.execute(
            """
            INSERT INTO public.context (
                session_id, finance_pack, risk_pack, decision_pack
            )
            VALUES (%s, %s::json, %s::json, %s::json)
            RETURNING session_id
            """,
            (
                downstream_id,
                finance_pack.model_dump_json(),
                risk_pack.model_dump_json(),
                decision_pack.model_dump_json(),
            ),
        )
        inserted = cursor.fetchone()
        if inserted is None or int(inserted["session_id"]) != downstream_id:
            raise RuntimeError("Scenario pipeline context insert returned no row")

        entry["downstream"] = {
            "session_id": downstream_id,
            "status": "COMPLETE",
            "completed_at": datetime.now(UTC).isoformat(),
            "pending_approval_count": max(0, int(pending_approval_count)),
            "validation_reports": _json_safe(validation_reports or []),
            "persistence": "ATOMIC_FINANCE_RISK_DECISION",
        }
        cursor.execute(
            """
            UPDATE public.context
            SET "FinanceChange" = %s
            WHERE session_id = %s
            RETURNING session_id
            """,
            (_serialize_document(document), baseline_id),
        )
        updated = cursor.fetchone()
        if updated is None:
            raise RuntimeError("FinanceChange downstream update returned no row")
        cursor.execute(
            """
            UPDATE planner_private.crisis_change_audit
            SET execution_status = 'COMPLETE',
                after_session_id = %s,
                error_message = NULL,
                updated_at = now()
            WHERE scenario_id = %s
            """,
            (downstream_id, normalized_scenario_id),
        )
    return deepcopy(entry)


def record_crisis_pipeline_failure(
    *,
    scenario_id: str,
    baseline_session_id: int,
    scenario_session_id: int,
    error_message: str,
) -> dict[str, Any]:
    """Record a failed downstream attempt without persisting partial packs."""

    normalized_scenario_id = _required_text(scenario_id, "scenario_id")
    baseline_id = _positive_session_id(baseline_session_id)
    downstream_id = _positive_session_id(scenario_session_id)
    with transaction_cursor() as cursor:
        cursor.execute(
            """
            SELECT "FinanceChange" AS finance_change
            FROM public.context
            WHERE session_id = %s
            FOR UPDATE
            """,
            (baseline_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise LookupError(
                f"Pipeline context not found: session_id={baseline_id}"
            )
        document = _parse_document(row.get("finance_change"))
        entry = _scenario_entry(document, normalized_scenario_id)
        entry["downstream"] = {
            "session_id": downstream_id,
            "status": "FAILED",
            "failed_at": datetime.now(UTC).isoformat(),
            "error": _required_text(error_message, "error_message")[:2000],
            "partial_context_persisted": False,
        }
        cursor.execute(
            """
            UPDATE public.context
            SET "FinanceChange" = %s
            WHERE session_id = %s
            RETURNING session_id
            """,
            (_serialize_document(document), baseline_id),
        )
        if cursor.fetchone() is None:
            raise RuntimeError("FinanceChange failure update returned no row")
        cursor.execute(
            """
            UPDATE planner_private.crisis_change_audit
            SET execution_status = 'FAILED',
                after_session_id = %s,
                error_message = %s,
                updated_at = now()
            WHERE scenario_id = %s
            """,
            (
                downstream_id,
                entry["downstream"]["error"],
                normalized_scenario_id,
            ),
        )
    return deepcopy(entry)


def load_crisis_scenario(scenario_id: str) -> dict[str, Any]:
    normalized_scenario_id = _required_text(scenario_id, "scenario_id")
    rows = query_db(
        """
        SELECT session_id, "FinanceChange" AS finance_change
        FROM public.context
        WHERE "FinanceChange" IS NOT NULL
        """
    )
    matches: list[dict[str, Any]] = []
    for row in rows or []:
        document = _parse_document(row.get("finance_change"))
        matches.extend(
            item
            for item in document["scenarios"]
            if item["scenario_id"] == normalized_scenario_id
        )
    if not matches:
        raise LookupError(f"Crisis scenario not found: {normalized_scenario_id}")
    if len(matches) > 1:
        raise RuntimeError(
            f"Duplicate Crisis scenario across context rows: {normalized_scenario_id}"
        )
    return matches[0]


def load_crisis_scenario_inputs(scenario_id: str) -> dict[str, Any]:
    """Return the immutable run-local data snapshot stored for a scenario."""

    entry = load_crisis_scenario(scenario_id)
    canonical_pack = entry.get("finance_pack")
    canonical_inputs = (
        canonical_pack.get("baseline_inputs")
        if isinstance(canonical_pack, dict)
        else None
    )
    result = entry.get("result_payload")
    if not isinstance(result, dict):
        raise ValueError("Crisis scenario result_payload must be an object")
    finance_pack = result.get("finance_pack")
    pack_inputs = (
        finance_pack.get("baseline_inputs")
        if isinstance(finance_pack, dict)
        else None
    )
    legacy_inputs = result.get("scenario_inputs")
    finance = result.get("finance_result")
    if legacy_inputs is None and isinstance(finance, dict):
        legacy_inputs = finance.get("scenario_inputs")
    if (
        isinstance(pack_inputs, dict)
        and isinstance(legacy_inputs, dict)
        and _json_safe(pack_inputs) != _json_safe(legacy_inputs)
    ):
        raise ValueError(
            "Crisis scenario Finance pack inputs do not match "
            "finance_result.scenario_inputs"
        )
    if (
        isinstance(canonical_inputs, dict)
        and isinstance(pack_inputs, dict)
        and _json_safe(canonical_inputs) != _json_safe(pack_inputs)
    ):
        raise ValueError(
            "Crisis scenario canonical Finance pack does not match "
            "result_payload.finance_pack"
        )
    inputs = (
        canonical_inputs
        if canonical_inputs is not None
        else pack_inputs
        if pack_inputs is not None
        else legacy_inputs
    )
    if not isinstance(inputs, dict):
        raise ValueError("Crisis scenario does not contain scenario_inputs")
    return _json_safe(inputs)


def list_crisis_scenarios(
    baseline_session_id: int,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    normalized_session_id = _positive_session_id(baseline_session_id)
    rows = query_db(
        """
        SELECT "FinanceChange" AS finance_change
        FROM public.context
        WHERE session_id = %s
        """,
        (normalized_session_id,),
    )
    if not rows:
        raise LookupError(
            f"Pipeline context not found: session_id={normalized_session_id}"
        )
    scenarios = list(_parse_document(rows[0].get("finance_change"))["scenarios"])
    scenarios.reverse()
    return scenarios[: max(1, min(int(limit), 500))]


__all__ = [
    "commit_crisis_pipeline_context",
    "FINANCE_CHANGE_SCHEMA_VERSION",
    "FINANCE_PACK_SCHEMA_NAME",
    "list_crisis_scenarios",
    "load_crisis_scenario",
    "load_crisis_scenario_inputs",
    "record_crisis_pipeline_failure",
    "save_crisis_scenario",
]
