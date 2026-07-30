"""Backward-compatible service facade for the Crisis Planner."""

from __future__ import annotations

import asyncio
import logging
from threading import Lock
from time import monotonic

from app.Agent.plannerAgent import (
    PlannerAgentExecutionError,
    get_planner_service_tier,
    run_planner_agent,
    run_planner_bootstrap,
    run_planner_execution,
)
from app.database import planner_store
from app.database.repository import query_db
from app.schema.plannerAgent import (
    CrisisPlannerOutput,
    PlannerChatResponse,
    PlannerContractCandidate,
    PlannerScenarioExecutionResult,
)
from app.service.credit_profile import load_contract_credit_profiles
from app.service.planner.baseline import load_contract_baseline
from app.service.planner.catalog import (
    ContractCatalogSnapshot,
    build_contract_catalog_snapshot,
    retrieve_contract_candidates,
)
from app.service.planner.config import (
    contract_catalog_ttl_seconds,
    planner_timeout_seconds,
)
from app.service.planner.errors import (
    PlannerAgentTimeoutError,
    PlannerContractNotFoundError,
    PlannerDraftConflictError,
    PlannerDraftNotFoundError,
)
from app.service.planner.metrics import (
    PlannerChatExecution,
    PlannerRequestMetrics,
)
from app.service.planner.workflow import PlannerWorkflow
from app.service.planner_session import SupabasePlannerSession

_MEMORY_MESSAGE_LIMIT = 12
_contract_catalog_lock = Lock()
_contract_catalog_cache: tuple[float, ContractCatalogSnapshot] | None = None
logger = logging.getLogger("uvicorn.error.planner")

def _normalize_message(message: str) -> str:
    normalized = message.strip()
    if not normalized:
        raise ValueError("message must not be blank")
    if len(normalized) > 4_000:
        raise ValueError("message exceeds 4000 characters")
    return normalized


def load_planner_contract_candidates() -> list[PlannerContractCandidate]:
    """Read the compact allowlist used by the first Planner turn."""

    rows = query_db(
        """
        SELECT c.contract_id, c.customer_id, cu.customer_name,
               c.description, c.status
        FROM public.contract AS c
        LEFT JOIN public.customer AS cu ON cu.customer_id = c.customer_id
        ORDER BY c.contract_id
        """,
    ) or []
    return [
        PlannerContractCandidate.model_validate(row)
        for row in rows
        if row.get("contract_id")
    ]


def get_cached_planner_contract_catalog() -> ContractCatalogSnapshot:
    """Return a short-lived catalog and its data-derived search index."""

    global _contract_catalog_cache
    now = monotonic()
    ttl = contract_catalog_ttl_seconds()
    with _contract_catalog_lock:
        if (
            _contract_catalog_cache is not None
            and now < _contract_catalog_cache[0]
        ):
            return _contract_catalog_cache[1]

        snapshot = build_contract_catalog_snapshot(
            load_planner_contract_candidates()
        )
        _contract_catalog_cache = (now + ttl, snapshot)
        return snapshot


def retrieve_planner_contract_candidates(
    message: str,
    catalog: ContractCatalogSnapshot,
    *,
    top_k: int | None = None,
) -> list[PlannerContractCandidate]:
    return retrieve_contract_candidates(
        message,
        catalog,
        top_k=top_k,
    )


def clear_planner_contract_catalog_cache() -> None:
    global _contract_catalog_cache
    with _contract_catalog_lock:
        _contract_catalog_cache = None


def load_planner_baseline(contract_id: str):
    """Compatibility wrapper around the read-only baseline repository."""

    return load_contract_baseline(
        contract_id,
        query=query_db,
        load_credit_profiles=load_contract_credit_profiles,
    )


def _workflow() -> PlannerWorkflow:
    """Bind patchable facade dependencies to one stateless workflow."""

    return PlannerWorkflow(
        run_bootstrap=run_planner_bootstrap,
        run_agent=run_planner_agent,
        get_catalog=get_cached_planner_contract_catalog,
        retrieve_contracts=retrieve_planner_contract_candidates,
        load_baseline=load_planner_baseline,
        get_service_tier=get_planner_service_tier,
        timeout_seconds=planner_timeout_seconds,
        session_factory=SupabasePlannerSession,
        store=planner_store,
        logger=logger,
        memory_message_limit=_MEMORY_MESSAGE_LIMIT,
    )


async def process_planner_chat_with_metrics(
    message: str,
    *,
    draft_id: str | None = None,
) -> PlannerChatExecution:
    return await _workflow().process_chat_with_metrics(
        _normalize_message(message),
        draft_id=draft_id,
    )


async def process_planner_chat(
    message: str,
    *,
    draft_id: str | None = None,
) -> PlannerChatResponse:
    execution = await process_planner_chat_with_metrics(
        message,
        draft_id=draft_id,
    )
    return execution.response


async def create_planner_draft(message: str) -> CrisisPlannerOutput:
    """Backward-compatible contract-only draft endpoint."""

    response = await process_planner_chat(message)
    if response.draft is None:
        raise ValueError(response.assistant_message)
    return response.draft


async def get_planner_draft(draft_id: str) -> CrisisPlannerOutput:
    return (await _workflow().load_draft(draft_id)).output


async def process_planner_message(
    draft_id: str,
    message: str,
) -> CrisisPlannerOutput:
    response = await process_planner_chat(message, draft_id=draft_id)
    if response.draft is None:
        raise PlannerAgentExecutionError(
            "Planner không trả draft cho lượt hội thoại hiện tại."
        )
    return response.draft


async def confirm_planner_draft(draft_id: str) -> CrisisPlannerOutput:
    """Freeze a ready draft without invoking the analysis pipeline."""

    workflow = _workflow()
    draft = await workflow.load_draft(draft_id)
    current = draft.output
    if current.status == "CONFIRMED":
        return current
    if current.status != "READY_FOR_CONFIRMATION":
        raise PlannerDraftConflictError(
            "draft must be READY_FOR_CONFIRMATION before confirm"
        )

    confirmed = CrisisPlannerOutput(
        draft_id=current.draft_id,
        contract_id=current.contract_id,
        status="CONFIRMED",
        assistant_message="Đã xác nhận mapping. Chưa chạy pipeline.",
        changes=current.changes,
        missing_fields=[],
        requires_confirmation=False,
    )
    return (
        await workflow.save_output(
            confirmed,
            expected_version=draft.version,
        )
    ).output


async def execute_planner_draft(
    draft_id: str,
    *,
    baseline_session_id: int,
    reference_date,
) -> PlannerScenarioExecutionResult:
    """Run the isolated post-confirmation Planner tool turn."""

    draft = await _workflow().load_draft(draft_id)
    if draft.output.status != "CONFIRMED":
        raise PlannerDraftConflictError(
            "draft must be CONFIRMED before scenario execution"
        )
    return await run_planner_execution(
        draft_id=draft_id,
        baseline_session_id=baseline_session_id,
        reference_date=reference_date,
    )


async def reset_planner_draft(draft_id: str) -> None:
    """Delete one draft and its cascaded session items."""

    try:
        await asyncio.to_thread(planner_store.delete_draft, draft_id)
    except planner_store.PlannerStoreNotFoundError as exc:
        raise PlannerDraftNotFoundError(draft_id) from exc


__all__ = [
    "ContractCatalogSnapshot",
    "PlannerAgentExecutionError",
    "PlannerAgentTimeoutError",
    "PlannerChatExecution",
    "PlannerContractNotFoundError",
    "PlannerDraftConflictError",
    "PlannerDraftNotFoundError",
    "PlannerRequestMetrics",
    "clear_planner_contract_catalog_cache",
    "confirm_planner_draft",
    "create_planner_draft",
    "execute_planner_draft",
    "get_cached_planner_contract_catalog",
    "get_planner_draft",
    "load_planner_baseline",
    "load_planner_contract_candidates",
    "process_planner_chat",
    "process_planner_chat_with_metrics",
    "process_planner_message",
    "reset_planner_draft",
    "retrieve_planner_contract_candidates",
]
