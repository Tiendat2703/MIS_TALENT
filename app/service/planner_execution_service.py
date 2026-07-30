"""Backend-owned execution of one canonical confirmed Planner draft."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import date
from typing import Any

from app.database import planner_store
from app.database.context_store import load_pipeline_context
from app.database.crisis_change_audit_store import (
    list_change_audits,
    update_scenario_execution,
)
from app.database.crisis_scenario_store import (
    load_crisis_scenario,
    save_crisis_scenario,
)
from app.schema.plannerAgent import PlannerScenarioExecutionResult
from app.service.pipeline_service import start_validated_pipeline_run
from app.service.planner.errors import (
    PlannerDraftConflictError,
    PlannerDraftNotFoundError,
)
from app.service.planner.scenario_materializer import (
    materialize_planner_scenario,
)
from app.tools.FinanceAgent.finance_data import load_all
from app.tools.writeLogs import verify_finance_baseline_snapshot


def _scenario_id(
    draft_id: str,
    version: int,
    baseline_session_id: int,
    baseline_hash: str,
    reference_date: date | None,
) -> str:
    canonical = json.dumps(
        {
            "draft_id": draft_id,
            "version": version,
            "baseline_session_id": baseline_session_id,
            "baseline_hash": baseline_hash,
            "reference_date": reference_date.isoformat() if reference_date else None,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:20].upper()
    return f"CRISIS-PLN-{digest}"


def _load_existing(scenario_id: str) -> dict[str, Any] | None:
    try:
        return load_crisis_scenario(scenario_id)
    except LookupError:
        return None


async def execute_confirmed_planner_draft(
    *,
    draft_id: str,
    baseline_session_id: int,
    reference_date: date | None,
) -> PlannerScenarioExecutionResult:
    """Create an immutable scenario, audit it, then start one validated run."""

    try:
        draft = await asyncio.to_thread(planner_store.load_draft, draft_id)
    except planner_store.PlannerStoreNotFoundError as exc:
        raise PlannerDraftNotFoundError(draft_id) from exc
    if draft.output.status != "CONFIRMED":
        raise PlannerDraftConflictError(
            "draft must be CONFIRMED before scenario execution"
        )

    context = await asyncio.to_thread(
        load_pipeline_context,
        baseline_session_id,
    )
    if draft.output.contract_id not in context.finance_pack.contract_ids:
        raise ValueError(
            "baseline_session_id does not contain the draft contract"
        )
    verified = verify_finance_baseline_snapshot({
        "baseline_inputs": context.finance_pack.baseline_inputs,
        "baseline_metadata": context.finance_pack.baseline_metadata,
    })
    baseline_hash = verified["source_snapshot_hash"]
    scenario_id = _scenario_id(
        draft_id,
        draft.version,
        baseline_session_id,
        baseline_hash,
        reference_date,
    )

    existing = await asyncio.to_thread(_load_existing, scenario_id)
    if existing is None:
        source_data = await asyncio.to_thread(load_all)
        scenario_inputs, audit_rows = await asyncio.to_thread(
            materialize_planner_scenario,
            draft,
            source_data,
            baseline_inputs=context.finance_pack.baseline_inputs,
            baseline_hash=baseline_hash,
            baseline_session_id=baseline_session_id,
            scenario_id=scenario_id,
        )
        await asyncio.to_thread(
            save_crisis_scenario,
            scenario_id=scenario_id,
            baseline_session_id=baseline_session_id,
            graph_id=f"PLANNER-{draft_id}-v{draft.version}",
            request_payload={
                "draft_id": draft_id,
                "draft_version": draft.version,
                "contract_id": draft.output.contract_id,
                "changes": [
                    item.model_dump(mode="json")
                    for item in draft.output.changes
                ],
                "reference_date": (
                    reference_date.isoformat() if reference_date else None
                ),
            },
            result_payload={
                "scenario_inputs": scenario_inputs,
                "baseline_hash": baseline_hash,
                "draft_version": draft.version,
                "change_count": len(draft.output.changes),
            },
            status="COMPLETE",
            audit_rows=audit_rows,
        )
    else:
        audit_rows = await asyncio.to_thread(list_change_audits, scenario_id)
        prior_session = next(
            (
                row.get("after_session_id")
                for row in audit_rows
                if row.get("after_session_id")
            ),
            None,
        )
        if prior_session is not None:
            prior_status = str(
                audit_rows[0].get("execution_status") or "RUNNING"
            ).upper()
            return PlannerScenarioExecutionResult(
                draft_id=draft_id,
                scenario_id=scenario_id,
                baseline_session_id=baseline_session_id,
                after_session_id=int(prior_session),
                status=prior_status,
            )

    try:
        started = await start_validated_pipeline_run(
            existing_contract_id=draft.output.contract_id,
            scenario=scenario_id,
            reference_date=reference_date,
        )
        after_session_id = int(started["session_id"])
        await asyncio.to_thread(
            update_scenario_execution,
            scenario_id,
            status="RUNNING",
            after_session_id=after_session_id,
        )
    except Exception as exc:
        await asyncio.to_thread(
            update_scenario_execution,
            scenario_id,
            status="FAILED",
            error_message=f"{type(exc).__name__}: {exc}",
        )
        raise

    return PlannerScenarioExecutionResult(
        draft_id=draft_id,
        scenario_id=scenario_id,
        baseline_session_id=baseline_session_id,
        after_session_id=after_session_id,
        status="RUNNING",
    )


__all__ = ["execute_confirmed_planner_draft"]
