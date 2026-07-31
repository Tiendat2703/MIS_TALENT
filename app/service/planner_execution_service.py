"""Graph-aware execution of one canonical confirmed Planner draft."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import partial
import hashlib
import json
from typing import Any

from app.database import planner_store
from app.database.context_store import (
    PipelineContextRecord,
    activate_staged_pipeline_context,
    allocate_session_id,
    discard_staged_pipeline_context,
    get_staged_pipeline_context,
    load_pipeline_context,
    stage_pipeline_context,
)
from app.database.crisis_scenario_store import (
    commit_crisis_pipeline_context,
    load_crisis_scenario,
    record_crisis_pipeline_failure,
)
from app.schema.crisis_scenario import CrisisBatchScenarioCreateRequest
from app.schema.handoff_packs import FinanceBatchPack
from app.schema.plannerAgent import (
    CrisisDraft,
    PlannerScenarioExecutionResult,
)
from app.service import crisis_scenario_service
from app.service.calculation_graph_service import (
    parse_calculation_graph_from_context,
)
from app.service.planner.crisis_adapter import (
    build_planner_crisis_request,
)
from app.service.planner.errors import (
    PlannerDraftConflictError,
    PlannerDraftNotFoundError,
)
from app.tools.writeLogs import verify_finance_baseline_snapshot


@dataclass(frozen=True)
class _PreparedExecution:
    draft: CrisisDraft
    context: PipelineContextRecord
    baseline_hash: str
    graph_id: str
    scenario_id: str
    request: CrisisBatchScenarioCreateRequest


def _scenario_id(
    draft_id: str,
    version: int,
    baseline_session_id: int,
    baseline_hash: str,
) -> str:
    canonical = json.dumps(
        {
            "draft_id": draft_id,
            "version": version,
            "baseline_session_id": baseline_session_id,
            "baseline_hash": baseline_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:20].upper()
    return f"CRISIS-PLN-{digest}"


def _load_draft(draft_id: str) -> CrisisDraft:
    try:
        return planner_store.load_draft(draft_id)
    except planner_store.PlannerStoreNotFoundError as exc:
        raise PlannerDraftNotFoundError(draft_id) from exc


def _prepare_execution(
    draft: CrisisDraft,
    baseline_session_id: int,
    *,
    require_confirmed: bool,
) -> _PreparedExecution:
    if require_confirmed and draft.output.status != "CONFIRMED":
        raise PlannerDraftConflictError(
            "draft must be CONFIRMED before scenario execution"
        )
    if not require_confirmed and draft.output.status not in {
        "READY_FOR_CONFIRMATION",
        "CONFIRMED",
    }:
        raise PlannerDraftConflictError(
            "draft must be READY_FOR_CONFIRMATION before confirm"
        )
    bound_session_id = draft.baseline.execution_baseline_session_id
    bound_hash = draft.baseline.execution_baseline_hash
    if require_confirmed:
        if bound_session_id is None or bound_hash is None:
            raise PlannerDraftConflictError(
                "confirmed draft is not bound to a Finance baseline"
            )
        if bound_session_id != baseline_session_id:
            raise PlannerDraftConflictError(
                "confirmed draft is bound to another baseline_session_id"
            )

    context = load_pipeline_context(baseline_session_id)
    if context.risk_pack is None or context.decision_pack is None:
        raise ValueError(
            "baseline_session_id must reference a completed pipeline context"
        )
    verified = verify_finance_baseline_snapshot(
        context.finance_pack.model_dump(mode="python")
    )
    baseline_hash = verified["source_snapshot_hash"]
    if bound_hash is not None and bound_hash != baseline_hash:
        raise PlannerDraftConflictError(
            "confirmed draft baseline hash no longer matches the context"
        )
    graph = parse_calculation_graph_from_context(context)
    scenario_id = _scenario_id(
        draft.output.draft_id,
        draft.version,
        baseline_session_id,
        baseline_hash,
    )
    request = build_planner_crisis_request(
        draft,
        baseline_session_id=baseline_session_id,
        baseline_hash=baseline_hash,
        graph_id=graph.graph_id,
        scenario_id=scenario_id,
        finance_pack=context.finance_pack,
    )
    return _PreparedExecution(
        draft=draft,
        context=context,
        baseline_hash=baseline_hash,
        graph_id=graph.graph_id,
        scenario_id=scenario_id,
        request=request,
    )


def _load_existing(scenario_id: str) -> dict[str, Any] | None:
    try:
        return load_crisis_scenario(scenario_id)
    except LookupError:
        return None


def _existing_result(
    prepared: _PreparedExecution,
) -> PlannerScenarioExecutionResult | None:
    entry = _load_existing(prepared.scenario_id)
    if entry is None:
        return None
    if (
        int(entry.get("baseline_session_id") or 0)
        != prepared.request.baseline_session_id
        or entry.get("graph_id") != prepared.graph_id
    ):
        raise PlannerDraftConflictError(
            "existing Planner scenario does not match the selected baseline"
        )

    request_payload = entry.get("request_payload")
    expected_provenance = {
        "draft_id": prepared.draft.output.draft_id,
        "draft_version": prepared.draft.version,
        "baseline_hash": prepared.baseline_hash,
    }
    if not isinstance(request_payload, dict) or any(
        request_payload.get(key) != value
        for key, value in expected_provenance.items()
    ):
        raise PlannerDraftConflictError(
            "existing Planner scenario provenance does not match the draft"
        )

    result_payload = entry.get("result_payload")
    if not isinstance(result_payload, dict):
        raise ValueError("existing Planner scenario has invalid result_payload")
    FinanceBatchPack.model_validate(result_payload.get("finance_pack"))
    calculators = result_payload.get("calculators_run")
    if not isinstance(calculators, list) or not calculators:
        finance_result = result_payload.get("finance_result")
        calculators = (
            finance_result.get("calculators_run")
            if isinstance(finance_result, dict)
            else None
        )
    if not isinstance(calculators, list) or not calculators:
        raise ValueError(
            "existing Planner scenario does not contain calculators_run"
        )
    if str(entry.get("status") or "").upper() != "COMPLETE":
        raise PlannerDraftConflictError(
            "existing Planner scenario is not COMPLETE"
        )
    downstream = entry.get("downstream")
    if not isinstance(downstream, dict) or downstream.get("status") != "COMPLETE":
        return None
    scenario_session_id = int(downstream.get("session_id") or 0)
    if scenario_session_id <= 0:
        raise ValueError(
            "existing Planner scenario has invalid downstream session_id"
        )
    downstream_context = load_pipeline_context(scenario_session_id)
    if (
        downstream_context.risk_pack is None
        or downstream_context.decision_pack is None
    ):
        raise ValueError(
            "completed Planner scenario is missing Risk/Decision packages"
        )
    return PlannerScenarioExecutionResult(
        draft_id=prepared.draft.output.draft_id,
        scenario_id=prepared.scenario_id,
        baseline_session_id=prepared.request.baseline_session_id,
        scenario_session_id=scenario_session_id,
        status="COMPLETE",
        graph_id=prepared.graph_id,
        calculators_run=[str(value) for value in calculators],
    )


def _existing_finance_pack(
    prepared: _PreparedExecution,
) -> tuple[FinanceBatchPack, list[str], int | None] | None:
    """Return a previously persisted FinanceChange for downstream retry."""

    entry = _load_existing(prepared.scenario_id)
    if entry is None:
        return None
    # Reuse all provenance/schema validation in the idempotency reader. A
    # completed downstream returns there; an incomplete/failed one returns None
    # only after validating the Finance scenario itself.
    completed = _existing_result(prepared)
    if completed is not None:
        return (
            FinanceBatchPack.model_validate(entry["finance_pack"]),
            list(completed.calculators_run),
            completed.scenario_session_id,
        )
    result_payload = entry["result_payload"]
    finance_pack = FinanceBatchPack.model_validate(
        entry.get("finance_pack") or result_payload.get("finance_pack")
    )
    calculators = result_payload.get("calculators_run")
    if not isinstance(calculators, list) or not calculators:
        calculators = result_payload["finance_result"].get("calculators_run")
    downstream = entry.get("downstream")
    retry_session_id = (
        int(downstream.get("session_id") or 0)
        if isinstance(downstream, dict)
        else 0
    )
    return (
        finance_pack,
        [str(value) for value in calculators],
        retry_session_id if retry_session_id > 0 else None,
    )


async def validate_planner_draft_execution(
    draft: CrisisDraft,
    *,
    baseline_session_id: int,
) -> str:
    """Fail before Confirm writes when the selected baseline cannot run the draft."""

    prepared = await asyncio.to_thread(
        _prepare_execution,
        draft,
        baseline_session_id,
        require_confirmed=False,
    )
    return prepared.baseline_hash


async def find_existing_planner_execution(
    *,
    draft_id: str,
    baseline_session_id: int,
) -> PlannerScenarioExecutionResult | None:
    """Return an already completed deterministic scenario without calling the tool."""

    draft = await asyncio.to_thread(_load_draft, draft_id)
    prepared = await asyncio.to_thread(
        _prepare_execution,
        draft,
        baseline_session_id,
        require_confirmed=True,
    )
    return await asyncio.to_thread(_existing_result, prepared)


async def execute_confirmed_planner_draft(
    *,
    draft_id: str,
    baseline_session_id: int,
) -> PlannerScenarioExecutionResult:
    """Create FinanceChange, run staged Risk–Decision, then atomically persist."""

    draft = await asyncio.to_thread(_load_draft, draft_id)
    prepared = await asyncio.to_thread(
        _prepare_execution,
        draft,
        baseline_session_id,
        require_confirmed=True,
    )
    existing = await asyncio.to_thread(_existing_result, prepared)
    if existing is not None:
        return existing

    persisted_finance = await asyncio.to_thread(
        _existing_finance_pack,
        prepared,
    )
    if persisted_finance is None:
        try:
            envelope = await asyncio.to_thread(
                partial(
                    crisis_scenario_service.create_crisis_batch_scenario,
                    prepared.request,
                    context_record=prepared.context,
                )
            )
        except ValueError as exc:
            # A concurrent request may have persisted the same deterministic
            # FinanceChange. Continue from that immutable package.
            if "already exists" not in str(exc):
                raise
            persisted_finance = await asyncio.to_thread(
                _existing_finance_pack,
                prepared,
            )
            if persisted_finance is None:
                raise
        else:
            if envelope.status != "COMPLETE":
                raise RuntimeError(
                    "Planner Finance scenario did not complete deterministically"
                )
            persisted_finance = (
                envelope.finance_pack,
                list(envelope.calculators_run),
                None,
            )

    finance_pack, calculators_run, retry_session_id = persisted_finance
    scenario_session_id = retry_session_id or await asyncio.to_thread(
        allocate_session_id
    )
    await asyncio.to_thread(
        stage_pipeline_context,
        scenario_session_id,
        finance_pack,
    )
    reference_date = finance_pack.baseline_inputs.get("invoice_reference_date")
    from datetime import date

    parsed_reference_date = (
        date.fromisoformat(str(reference_date))
        if reference_date is not None
        else None
    )
    try:
        from app.Agent.validated_pipeline import (
            run_validated_downstream_pipeline,
        )

        with activate_staged_pipeline_context(scenario_session_id):
            downstream_result = await run_validated_downstream_pipeline(
                session_id=scenario_session_id,
                scenario_id=prepared.scenario_id,
                source_data=finance_pack.baseline_inputs,
                reference_date=parsed_reference_date,
            )
            if downstream_result.status != "COMPLETE":
                raise RuntimeError(
                    "Crisis downstream pipeline did not pass all validation gates: "
                    f"{downstream_result.status}"
                )
            staged = get_staged_pipeline_context(scenario_session_id)
            if staged.risk_pack is None or staged.decision_pack is None:
                raise RuntimeError(
                    "Crisis downstream pipeline did not produce all packages"
                )
            await asyncio.to_thread(
                commit_crisis_pipeline_context,
                scenario_id=prepared.scenario_id,
                baseline_session_id=baseline_session_id,
                scenario_session_id=scenario_session_id,
                finance_pack=staged.finance_pack,
                risk_pack=staged.risk_pack,
                decision_pack=staged.decision_pack,
                pending_approval_count=len(
                    downstream_result.pending_approvals
                ),
                validation_reports=[
                    report.model_dump(mode="json")
                    for report in downstream_result.validation_reports
                ],
            )
    except Exception as exc:
        try:
            await asyncio.to_thread(
                record_crisis_pipeline_failure,
                scenario_id=prepared.scenario_id,
                baseline_session_id=baseline_session_id,
                scenario_session_id=scenario_session_id,
                error_message=f"{type(exc).__name__}: {exc}",
            )
        except Exception as persistence_exc:
            print(
                "[planner-execution] could not record downstream failure "
                f"for {prepared.scenario_id}: "
                f"{type(persistence_exc).__name__}: {persistence_exc}"
            )
        raise
    else:
        discard_staged_pipeline_context(scenario_session_id)

    return PlannerScenarioExecutionResult(
        draft_id=draft_id,
        scenario_id=prepared.scenario_id,
        baseline_session_id=baseline_session_id,
        scenario_session_id=scenario_session_id,
        status="COMPLETE",
        graph_id=prepared.graph_id,
        calculators_run=calculators_run,
    )


__all__ = [
    "execute_confirmed_planner_draft",
    "find_existing_planner_execution",
    "validate_planner_draft_execution",
]
