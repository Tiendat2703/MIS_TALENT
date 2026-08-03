"""Independent, lazy-loaded HTTP surface for Crisis Planner drafts."""

from __future__ import annotations

import json
import os
import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from fastapi.responses import StreamingResponse

from app.schema.plannerAgent import (
    CreatePlannerDraftRequest,
    CrisisPlannerOutput,
    PlannerChatRequest,
    PlannerChatResponse,
    PlannerExecuteRequest,
    PlannerMessageRequest,
    PlannerResetResponse,
    PlannerScenarioExecutionResult,
    ManualDraftCheckRequest,
    ManualDraftCheckResponse,
    ManualPlannerOptions,
    PlannerContractCandidate,
)
from app.schema.planner_trace import PlannerScenarioTrace

router = APIRouter(prefix="/planner", tags=["crisis-planner"])


def _planner_enabled() -> bool:
    return os.getenv("PLANNER_ENABLED", "true").strip().casefold() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _planner_service() -> Any:
    if not _planner_enabled():
        raise HTTPException(status_code=404, detail="Planner is disabled")
    from app.service import planner_service

    return planner_service


def _raise_service_error(service: Any, exc: Exception) -> None:
    if isinstance(
        exc,
        (service.PlannerDraftNotFoundError, service.PlannerContractNotFoundError),
    ):
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    if isinstance(exc, service.PlannerDraftConflictError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, service.PlannerAgentTimeoutError):
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    if isinstance(exc, service.PlannerAgentExecutionError):
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise exc


@router.post("/chat", response_model=PlannerChatResponse)
async def chat(
    payload: PlannerChatRequest,
    response: Response,
) -> PlannerChatResponse:
    service = _planner_service()
    try:
        execution = await service.process_planner_chat_with_metrics(
            payload.message,
            draft_id=payload.draft_id,
        )
        response.headers["Server-Timing"] = execution.metrics.server_timing()
        return execution.response
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.post(
    "/drafts",
    response_model=CrisisPlannerOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_draft(payload: CreatePlannerDraftRequest) -> CrisisPlannerOutput:
    service = _planner_service()
    try:
        return await service.create_planner_draft(payload.message)
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.get("/manual/contracts", response_model=list[PlannerContractCandidate])
async def manual_contracts() -> list[PlannerContractCandidate]:
    service = _planner_service()
    try:
        return await asyncio.to_thread(
            service.load_planner_contract_candidates
        )
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.get(
    "/manual/contracts/{contract_id}/options",
    response_model=ManualPlannerOptions,
)
async def manual_options(contract_id: str) -> ManualPlannerOptions:
    service = _planner_service()
    try:
        return await asyncio.to_thread(
            service.get_manual_planner_options,
            contract_id,
        )
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.post(
    "/manual/drafts/check",
    response_model=ManualDraftCheckResponse,
)
async def manual_check(
    payload: ManualDraftCheckRequest,
) -> ManualDraftCheckResponse:
    service = _planner_service()
    try:
        return await service.check_manual_planner_draft(payload)
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.get("/drafts/{draft_id}", response_model=CrisisPlannerOutput)
async def get_draft(draft_id: str) -> CrisisPlannerOutput:
    service = _planner_service()
    try:
        return await service.get_planner_draft(draft_id)
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.post("/drafts/{draft_id}/messages", response_model=CrisisPlannerOutput)
async def add_message(
    draft_id: str,
    payload: PlannerMessageRequest,
) -> CrisisPlannerOutput:
    service = _planner_service()
    try:
        return await service.process_planner_message(draft_id, payload.message)
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.post(
    "/drafts/{draft_id}/confirm",
    response_model=PlannerScenarioExecutionResult,
)
async def confirm_draft(
    draft_id: str,
    payload: PlannerExecuteRequest | None = None,
) -> PlannerScenarioExecutionResult:
    service = _planner_service()
    try:
        # Pass None so the service resolves the baseline from the draft's own
        # contract; the newest run may cover a different one.
        return await service.confirm_planner_draft(
            draft_id,
            baseline_session_id=(
                payload.baseline_session_id if payload is not None else None
            ),
        )
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.post(
    "/drafts/{draft_id}/execute",
    response_model=PlannerScenarioExecutionResult,
)
async def execute_draft(
    draft_id: str,
    payload: PlannerExecuteRequest,
) -> PlannerScenarioExecutionResult:
    service = _planner_service()
    try:
        return await service.execute_planner_draft(
            draft_id,
            baseline_session_id=payload.baseline_session_id,
        )
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.post("/drafts/{draft_id}/confirm/start")
async def start_confirm_stream(draft_id: str) -> dict[str, Any]:
    """Begin the confirm in the background so its trace can be followed live.

    ``/confirm`` stays synchronous for callers that want the finished result;
    this returns as soon as the run is scheduled.
    """

    service = _planner_service()
    try:
        from app.service.planner_stream_service import start_confirm_run

        return start_confirm_run(draft_id)
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.get("/drafts/{draft_id}/events")
async def confirm_events(draft_id: str) -> Response:
    """SSE trace of one confirm run, replaying anything already recorded."""

    _planner_service()
    from app.service.planner_stream_service import stream_confirm_events

    async def generate():
        async for event in stream_confirm_events(draft_id):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/scenarios/{scenario_id}/trace",
    response_model=PlannerScenarioTrace,
)
async def read_scenario_trace(scenario_id: str) -> PlannerScenarioTrace:
    """Return the recorded execution of one scenario for the Planner UI.

    Finance's SDK agent is never called by a Crisis run, so this is how the UI
    shows which recalculation the graph actually required.
    """

    service = _planner_service()
    try:
        from app.service.planner_trace_service import build_scenario_trace

        return await asyncio.to_thread(build_scenario_trace, scenario_id)
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


@router.post("/drafts/{draft_id}/reset", response_model=PlannerResetResponse)
async def reset_draft(draft_id: str) -> PlannerResetResponse:
    service = _planner_service()
    try:
        await service.reset_planner_draft(draft_id)
        return PlannerResetResponse(draft_id=draft_id)
    except Exception as exc:
        _raise_service_error(service, exc)
        raise


__all__ = ["router"]
