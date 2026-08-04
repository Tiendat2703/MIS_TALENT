import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from agents import function_tool
from pydantic import BaseModel
from psycopg2 import sql
from psycopg2.extras import Json

from app.Agent.bus import event_bus
from app.database.repository import query_db


DEFAULT_LOG_TABLE = "LogsAgent"
DB_LOG_COLUMNS = {
    "financelogs": "FinanceLogs",
    "risklogs": "RiskLogs",
    "decisionlog": "DecisionLogs",
    "validatorlogs": "ValidatorLogs",
}

# v3 adds ``bank_txn``. Risk scores RR-001 from portfolio transactions, and a
# Crisis run rebuilds its evidence from this snapshot alone; without the section
# the rule silently reads an empty list and a Critical finding disappears from
# the scenario. v2 baselines stay readable so scenarios already stored against
# them keep replaying.
FINANCE_BASELINE_SCHEMA_VERSION = "finance-baseline-v3"
FINANCE_BASELINE_V2_SCHEMA_VERSION = "finance-baseline-v2"
FINANCE_BASELINE_LEGACY_SCHEMA_VERSION = "finance-baseline-v1"
FINANCE_BASELINE_SUPPORTED_SCHEMA_VERSIONS = frozenset({
    FINANCE_BASELINE_LEGACY_SCHEMA_VERSION,
    FINANCE_BASELINE_V2_SCHEMA_VERSION,
    FINANCE_BASELINE_SCHEMA_VERSION,
})
_FINANCE_BASELINE_V2_SECTIONS = frozenset({
    "orders",
    "cashflow",
    "profile",
    "contracts",
    "invoices",
    "invoice_reference_date",
})
FINANCE_BASELINE_REQUIRED_SECTIONS: dict[str, frozenset[str]] = {
    FINANCE_BASELINE_V2_SCHEMA_VERSION: _FINANCE_BASELINE_V2_SECTIONS,
    FINANCE_BASELINE_SCHEMA_VERSION: _FINANCE_BASELINE_V2_SECTIONS | {"bank_txn"},
}
FINANCE_FORMULA_VERSION = "finance-formulas-v1"

_FINANCE_ORDER_BASELINE_FIELDS = (
    "order_id",
    "contract_id",
    "service_id",
    "order_date",
    "due_date",
    "status",
    # Keep Finance's source-field name.  ``revenue`` is retained only when a
    # legacy source actually supplied it; it is never renamed into
    # ``order_revenue`` here.
    "order_revenue",
    "revenue",
    "estimated_cost",
)
_FINANCE_CASHFLOW_BASELINE_FIELDS = (
    "month",
    "expected_cash_in",
    "expected_cash_out",
    "direct_cost",
    "opex",
    "cash_reserve_minimum",
    "projected_closing_cash",
)
_FINANCE_PROFILE_BASELINE_FIELDS = (
    # ``analyze_margin`` currently reads this field. ``analyze_liquidity`` gets
    # its reserve threshold from each cashflow row and reads no profile field.
    "target_gross_margin",
)
_FINANCE_CONTRACT_BASELINE_FIELDS = (
    "contract_id",
    "contract_value",
    "start_date",
    "end_date",
    "status",
    "payment_terms",
)
_FINANCE_BANK_TXN_BASELINE_FIELDS = (
    "txn_id",
    "txn_date",
    "bank",
    "account_id",
    "direction",
    "description",
    "amount",
    "counterparty_id",
    "txn_status",
    # RR-001 compares this against its published threshold.
    "transaction_risk_score",
)
_FINANCE_INVOICE_BASELINE_FIELDS = (
    "invoice_id",
    "order_id",
    # Some sources denormalize contract_id onto invoices. Preserve it when it
    # exists, but never infer it here; order.contract_id is the canonical join.
    "contract_id",
    "invoice_amount",
    # Keep the lifecycle dates needed to validate a future due-date Crisis.
    # ``issue_date`` is the invoice issuance date; ``due_date`` is the planned
    # receipt date used by forecast cashflow, not proof of actual payment.
    "issue_date",
    "due_date",
    "paid_date",
    "status",
)


def _normalize_log_value(value: Any) -> Any:
    """Store JSON strings as JSON values and ordinary strings as JSON strings."""
    if not isinstance(value, str):
        return value

    stripped = value.strip()
    if not stripped:
        return value

    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return value


def _json_default(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return str(value)


def _json_safe(value: Any) -> Any:
    return json.loads(
        json.dumps(value, ensure_ascii=False, default=_json_default)
    )


def finance_baseline_hash(baseline_inputs: Mapping[str, Any]) -> str:
    """Return the canonical digest used to bind a scenario to its baseline."""

    if not isinstance(baseline_inputs, Mapping):
        raise TypeError("baseline_inputs must be an object")
    canonical_snapshot = json.dumps(
        _json_safe(dict(baseline_inputs)),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{sha256(canonical_snapshot).hexdigest()}"


def verify_finance_baseline_snapshot(
    finance_log: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate baseline version and detect any post-persistence modification."""

    if not isinstance(finance_log, Mapping):
        raise TypeError("finance_log must be an object")
    baseline_inputs = finance_log.get("baseline_inputs")
    metadata = finance_log.get("baseline_metadata")
    if not isinstance(baseline_inputs, Mapping):
        raise ValueError("FinanceLogs does not contain baseline_inputs")
    if not isinstance(metadata, Mapping):
        raise ValueError("FinanceLogs does not contain baseline_metadata")
    schema_version = metadata.get("schema_version")
    if schema_version not in FINANCE_BASELINE_SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            "Unsupported Finance baseline schema version: "
            f"{schema_version!r}"
        )
    if metadata.get("finance_formula_version") != FINANCE_FORMULA_VERSION:
        raise ValueError(
            "Unsupported Finance formula version: "
            f"{metadata.get('finance_formula_version')!r}"
        )
    observed_hash = finance_baseline_hash(baseline_inputs)
    expected_hash = metadata.get("source_snapshot_hash")
    if observed_hash != expected_hash:
        raise ValueError(
            "Finance baseline hash mismatch; the persisted baseline was modified"
        )
    required_sections = FINANCE_BASELINE_REQUIRED_SECTIONS.get(schema_version)
    if required_sections is not None:
        missing_sections = sorted(required_sections - set(baseline_inputs))
        if missing_sections:
            raise ValueError(
                f"Finance baseline {schema_version} is incomplete; "
                "missing sections: " + ", ".join(missing_sections)
            )
        _normalize_invoice_reference_date(
            baseline_inputs.get("invoice_reference_date")
        )
    return {
        "schema_version": schema_version,
        "finance_formula_version": metadata["finance_formula_version"],
        "source_snapshot_hash": observed_hash,
    }


def _project_finance_rows(
    value: Any,
    *,
    fields: tuple[str, ...],
    identity_field: str,
) -> list[dict[str, Any]]:
    """Select crisis-replay fields and make database row order deterministic."""
    if value is None:
        return []
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
    ):
        raise TypeError(f"Finance baseline section {identity_field!r} must be a list")

    rows: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise TypeError(
                f"Finance baseline row {identity_field!r}[{index}] must be an object"
            )
        # Omit fields that were absent in the source, but preserve explicit null
        # values because missing and null have different audit meanings.
        rows.append({
            field: item[field]
            for field in fields
            if field in item
        })
    rows.sort(
        key=lambda row: (
            str(row.get(identity_field) or ""),
            json.dumps(
                _json_safe(row),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    )
    return _json_safe(rows)


def _normalize_invoice_reference_date(value: Any) -> str:
    """Return one ISO date fixed at Finance-run time for invoice replay."""

    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if value is None:
        raise ValueError(
            "invoice_reference_date is required for Finance baseline v2"
        )

    normalized = str(value).strip()
    try:
        return date.fromisoformat(normalized).isoformat()
    except ValueError as exc:
        raise ValueError(
            "invoice_reference_date must be an ISO date (YYYY-MM-DD)"
        ) from exc


def build_finance_baseline_snapshot(
    finance_data: Mapping[str, Any],
    *,
    invoice_reference_date: date | datetime | str | None = None,
) -> dict[str, Any]:
    """Build the durable, minimal Finance input snapshot used by Crisis runs.

    A resolved ``invoice_reference_date`` produces the v2 snapshot used by new
    Finance runs. It adds only the contract and invoice fields required to
    resolve payment changes and deterministically reclassify invoices later.
    Calls without that date retain the v1 cost-only shape so historical
    backfills and fixtures remain loadable and verifiable.
    """
    if not isinstance(finance_data, Mapping):
        raise TypeError("finance_data must be an object")

    raw_profile = finance_data.get("profile") or {}
    if not isinstance(raw_profile, Mapping):
        raise TypeError("Finance baseline profile must be an object")

    baseline_inputs = {
        "orders": _project_finance_rows(
            finance_data.get("orders"),
            fields=_FINANCE_ORDER_BASELINE_FIELDS,
            identity_field="order_id",
        ),
        "cashflow": _project_finance_rows(
            finance_data.get("cashflow"),
            fields=_FINANCE_CASHFLOW_BASELINE_FIELDS,
            identity_field="month",
        ),
        "profile": _json_safe({
            field: raw_profile[field]
            for field in _FINANCE_PROFILE_BASELINE_FIELDS
            if field in raw_profile
        }),
    }
    resolved_reference_date = (
        invoice_reference_date
        if invoice_reference_date is not None
        else finance_data.get("invoice_reference_date")
    )
    schema_version = FINANCE_BASELINE_LEGACY_SCHEMA_VERSION
    if resolved_reference_date is not None:
        baseline_inputs.update({
            "contracts": _project_finance_rows(
                finance_data.get("contracts"),
                fields=_FINANCE_CONTRACT_BASELINE_FIELDS,
                identity_field="contract_id",
            ),
            "invoices": _project_finance_rows(
                finance_data.get("invoices"),
                fields=_FINANCE_INVOICE_BASELINE_FIELDS,
                identity_field="invoice_id",
            ),
            "invoice_reference_date": _normalize_invoice_reference_date(
                resolved_reference_date
            ),
            # Portfolio transactions are Risk evidence, not a Finance calculator
            # input, but a Crisis run rebuilds Risk from this snapshot alone.
            "bank_txn": _project_finance_rows(
                finance_data.get("bank_txn"),
                fields=_FINANCE_BANK_TXN_BASELINE_FIELDS,
                identity_field="txn_id",
            ),
        })
        schema_version = FINANCE_BASELINE_SCHEMA_VERSION
    snapshot_hash = finance_baseline_hash(baseline_inputs)

    record_counts = {
        "orders": len(baseline_inputs["orders"]),
        "cashflow": len(baseline_inputs["cashflow"]),
    }
    if schema_version == FINANCE_BASELINE_SCHEMA_VERSION:
        record_counts.update({
            "contracts": len(baseline_inputs["contracts"]),
            "invoices": len(baseline_inputs["invoices"]),
            "bank_txn": len(baseline_inputs["bank_txn"]),
        })

    return {
        "baseline_inputs": baseline_inputs,
        "baseline_metadata": {
            "schema_version": schema_version,
            "finance_formula_version": FINANCE_FORMULA_VERSION,
            "source_snapshot_hash": snapshot_hash,
            "source": _json_safe(finance_data.get("source")),
            "scenario": _json_safe(finance_data.get("scenario")),
            "record_counts": record_counts,
        },
    }


def build_agent_log_payload(
    session_id: int,
    stage: Literal["finance", "risk", "decision", "validator"],
    response: Any,
    *,
    finance_data: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one stage-owned log from real hook events and its structured output."""
    snapshot = event_bus.get_snapshot(session_id)
    if snapshot is None:
        raise ValueError(f"No hook log snapshot found for session_id={session_id}")

    normalized_response = _normalize_log_value(response)
    if (
        isinstance(normalized_response, dict)
        and "response" in normalized_response
        and "decisions" not in normalized_response
    ):
        normalized_response = normalized_response["response"]

    agent_name = {
        "finance": "Finance_Agent",
        "risk": "Risk_Agent",
        "decision": "Decision_Agent",
        "validator": "Validator_Agent",
    }[stage]
    stage_events = [
        event
        for event in snapshot.get("events", [])
        if event.get("agent") == agent_name
        or event.get("target_agent") == agent_name
    ]
    payload = {
        "session_id": session_id,
        "stage": stage,
        "agent_log": {
            "started_at": snapshot.get("started_at"),
            "updated_at": snapshot.get("updated_at"),
            "events": _json_safe(stage_events),
        },
        "response": _json_safe(normalized_response),
    }
    if stage == "finance" and finance_data is not None:
        payload.update(build_finance_baseline_snapshot(finance_data))
    return payload


def build_decision_log_payload(run_id: int, response: Any) -> dict[str, Any]:
    """Backward-compatible alias for callers that persist Decision logs."""
    return build_agent_log_payload(run_id, "decision", response)


def _to_db_value(value: Any) -> Any:
    if value is None:
        return None
    return Json(_normalize_log_value(value))


def _get_table_name() -> str:
    table_name = os.getenv("AGENT_LOG_TABLE", DEFAULT_LOG_TABLE).strip()
    if not table_name:
        raise ValueError("AGENT_LOG_TABLE must not be empty")
    return table_name


def _normalize_id(id: int | str) -> int:
    if isinstance(id, bool):
        raise ValueError("id must be a positive bigint")
    try:
        normalized_id = int(str(id).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("id must be a positive bigint") from exc
    if normalized_id <= 0:
        raise ValueError("id must be a positive bigint")
    return normalized_id


def upsert_agent_logs(
    id: int | str,
    financelogs: Any,
    risklogs: Any,
    decisionlog: Any,
    validatorlogs: Any,
) -> dict[str, Any]:
    """Upsert all four agent log columns for one shared run id."""
    normalized_id = _normalize_id(id)
    table_name = _get_table_name()
    column_identifiers = {
        key: sql.Identifier(value)
        for key, value in DB_LOG_COLUMNS.items()
    }

    statement = sql.SQL(
        """
        INSERT INTO {table} (
            id,
            {financelogs},
            {risklogs},
            {decisionlog},
            {validatorlogs}
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            {financelogs} = EXCLUDED.{financelogs},
            {risklogs} = EXCLUDED.{risklogs},
            {decisionlog} = EXCLUDED.{decisionlog},
            {validatorlogs} = EXCLUDED.{validatorlogs}
        RETURNING id
        """
    ).format(
        table=sql.Identifier(table_name),
        **column_identifiers,
    )

    rows = query_db(
        statement,
        (
            normalized_id,
            _to_db_value(financelogs),
            _to_db_value(risklogs),
            _to_db_value(decisionlog),
            _to_db_value(validatorlogs),
        ),
    )
    if not rows:
        raise RuntimeError("Agent log upsert completed without a returned row")

    return {
        "status": "upserted",
        "id": int(rows[0]["id"]),
        "table": table_name,
    }


def upsert_agent_logs_partial(
    id: int | str,
    *,
    financelogs: Any = None,
    risklogs: Any = None,
    decisionlog: Any = None,
    validatorlogs: Any = None,
) -> dict[str, Any]:
    """Upsert supplied logs while preserving existing logs owned by other agents."""
    normalized_id = _normalize_id(id)
    table_name = _get_table_name()
    values = {
        "financelogs": financelogs,
        "risklogs": risklogs,
        "decisionlog": decisionlog,
        "validatorlogs": validatorlogs,
    }
    supplied_columns = [
        key
        for key, value in values.items()
        if value is not None
    ]
    if not supplied_columns:
        raise ValueError("At least one agent log must be supplied")

    column_identifiers = {
        key: sql.Identifier(value)
        for key, value in DB_LOG_COLUMNS.items()
    }
    assignments = sql.SQL(", ").join(
        sql.SQL("{column} = EXCLUDED.{column}").format(
            column=column_identifiers[key]
        )
        for key in supplied_columns
    )
    statement = sql.SQL(
        """
        INSERT INTO {table} (
            id,
            {financelogs},
            {risklogs},
            {decisionlog},
            {validatorlogs}
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET {assignments}
        RETURNING id
        """
    ).format(
        table=sql.Identifier(table_name),
        assignments=assignments,
        **column_identifiers,
    )
    rows = query_db(
        statement,
        (
            normalized_id,
            *(_to_db_value(values[key]) for key in DB_LOG_COLUMNS),
        ),
    )
    if not rows:
        raise RuntimeError("Agent log upsert completed without a returned row")

    return {
        "status": "upserted",
        "id": int(rows[0]["id"]),
        "columns": [DB_LOG_COLUMNS[key] for key in supplied_columns],
        "table": table_name,
    }


@function_tool
def write_logs(
    id: int,
    financelogs: str | None,
    risklogs: str | None,
    decisionlog: str | None,
    validatorlogs: str | None,
) -> dict:
    """Upsert hook events and supplied agent responses by shared run id.

    Fields set to null are preserved when the id already exists. Each supplied
    field accepts a JSON-encoded string or ordinary text. DecisionLogs includes
    both the current event-bus snapshot and the supplied Decision response.
    """
    if decisionlog is not None:
        decisionlog = build_decision_log_payload(id, decisionlog)

    return upsert_agent_logs_partial(
        id=id,
        financelogs=financelogs,
        risklogs=risklogs,
        decisionlog=decisionlog,
        validatorlogs=validatorlogs,
    )


def read_agent_logs(id: int | str) -> dict[str, Any] | None:
    """Đọc lại bốn cột log của một run theo shared id. None nếu chưa có row."""
    normalized_id = _normalize_id(id)
    table_name = _get_table_name()
    statement = sql.SQL(
        "SELECT {financelogs}, {risklogs}, {decisionlog}, {validatorlogs} "
        "FROM {table} WHERE id = %s"
    ).format(
        table=sql.Identifier(table_name),
        **{
            key: sql.Identifier(value)
            for key, value in DB_LOG_COLUMNS.items()
        },
    )
    rows = query_db(statement, (normalized_id,))
    if not rows:
        return None
    row = rows[0]
    return {
        stage: _normalize_log_value(row.get(column))
        for stage, column in DB_LOG_COLUMNS.items()
    }


def persist_agent_stage_log(
    session_id: int,
    stage: Literal["finance", "risk", "decision", "validator"],
    response: Any,
    *,
    finance_data: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Application-owned persistence path; it never depends on an LLM tool call."""
    payload = build_agent_log_payload(
        session_id,
        stage,
        response,
        finance_data=finance_data,
    )
    if stage == "decision":
        try:
            from app.Agent.state_store import (
                active_scenario_approval_scope,
                read_approval_state_snapshot,
            )

            # The log row is keyed by session id alone, while a Crisis scenario
            # owns DecisionChange + scenario-scoped approval state. Writing any
            # scenario Decision response here would overwrite the baseline's
            # recovery copy, so scenario persistence stops at DecisionChange.
            if active_scenario_approval_scope() is not None:
                return payload
            payload["approval_state"] = read_approval_state_snapshot(session_id)
        except FileNotFoundError:
            # Standalone/legacy Decision logs may not have application state.
            pass
    keyword = {
        "finance": "financelogs",
        "risk": "risklogs",
        "decision": "decisionlog",
        "validator": "validatorlogs",
    }[stage]
    return upsert_agent_logs_partial(session_id, **{keyword: payload})


def fetch_decision_log(session_id: int) -> dict[str, Any] | None:
    """Load the durable Decision log used to recover approval state."""
    normalized_id = _normalize_id(session_id)
    statement = sql.SQL(
        "SELECT {decisionlog} AS decision_log FROM {table} WHERE id = %s"
    ).format(
        decisionlog=sql.Identifier(DB_LOG_COLUMNS["decisionlog"]),
        table=sql.Identifier(_get_table_name()),
    )
    rows = query_db(statement, (normalized_id,))
    if not rows:
        return None
    value = _normalize_log_value(rows[0].get("decision_log"))
    return value if isinstance(value, dict) else None


__all__ = [
    "build_agent_log_payload",
    "build_decision_log_payload",
    "build_finance_baseline_snapshot",
    "finance_baseline_hash",
    "fetch_decision_log",
    "persist_agent_stage_log",
    "read_agent_logs",
    "upsert_agent_logs",
    "upsert_agent_logs_partial",
    "verify_finance_baseline_snapshot",
    "write_logs",
]
