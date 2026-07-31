"""Independent, lazy-loaded HTTP surface for Crisis Planner drafts."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status

from app.schema.plannerAgent import (
    CreatePlannerDraftRequest,
    CrisisPlannerOutput,
    PlannerChatRequest,
    PlannerChatResponse,
    PlannerExecuteRequest,
    PlannerMessageRequest,
    PlannerResetResponse,
    PlannerScenarioExecutionResult,
)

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
        from app.service.planner.config import (
            planner_default_baseline_session_id,
        )

        return await service.confirm_planner_draft(
            draft_id,
            baseline_session_id=(
                payload.baseline_session_id
                if payload is not None
                else planner_default_baseline_session_id()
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
