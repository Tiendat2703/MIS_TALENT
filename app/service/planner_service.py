"""Backward-compatible service facade for the Crisis Planner."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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
    ManualDraftCheckRequest,
    ManualDraftCheckResponse,
    ManualPlannerOptions,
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
    planner_pinned_baseline_session_id,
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
_execution_lock_guard = Lock()
_execution_locks: dict[str, tuple[asyncio.Lock, int]] = {}
logger = logging.getLogger("uvicorn.error.planner")


@asynccontextmanager
async def _planner_execution_lock(draft_id: str) -> AsyncIterator[None]:
    """Serialize retries for one draft within the running backend process."""

    with _execution_lock_guard:
        lock, users = _execution_locks.get(
            draft_id,
            (asyncio.Lock(), 0),
        )
        _execution_locks[draft_id] = (lock, users + 1)

    acquired = False
    try:
        await lock.acquire()
        acquired = True
        yield
    finally:
        if acquired:
            lock.release()
        with _execution_lock_guard:
            current = _execution_locks.get(draft_id)
            if current is not None and current[0] is lock:
                if current[1] == 1:
                    _execution_locks.pop(draft_id, None)
                else:
                    _execution_locks[draft_id] = (
                        lock,
                        current[1] - 1,
                    )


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


def resolve_planner_baseline_session_id(
    contract_id: str | None = None,
) -> int:
    """Return the Finance baseline a Confirm without an explicit session uses.

    The newest completed pipeline run is the live baseline, so a Crisis Card is
    always measured against the latest Finance/Risk/Decision packages instead
    of a session id frozen in configuration.

    ``contract_id`` keeps that choice runnable: the newest run may be scoped to
    a different contract, and a baseline that does not cover the draft's
    contract can only fail later inside the Crisis adapter.
    """

    pinned = planner_pinned_baseline_session_id()
    if pinned is not None:
        return pinned
    from app.database.context_store import load_latest_baseline_session_id

    return load_latest_baseline_session_id(contract_id)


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


def get_manual_planner_options(contract_id: str) -> ManualPlannerOptions:
    from app.service.planner.manual import build_manual_options

    return build_manual_options(
        contract_id,
        candidates=load_planner_contract_candidates(),
        baseline_loader=load_planner_baseline,
        baseline_session_resolver=resolve_planner_baseline_session_id,
    )


async def check_manual_planner_draft(
    payload: ManualDraftCheckRequest,
) -> ManualDraftCheckResponse:
    from app.service.planner.manual import check_manual_draft

    return await check_manual_draft(
        payload,
        candidates=load_planner_contract_candidates(),
        baseline_loader=load_planner_baseline,
        baseline_session_resolver=resolve_planner_baseline_session_id,
    )


async def confirm_planner_draft(
    draft_id: str,
    *,
    baseline_session_id: int | None = None,
) -> PlannerScenarioExecutionResult:
    """Freeze a ready draft, then create its Finance scenario.

    ``baseline_session_id`` is resolved here rather than by the caller because
    only the loaded draft names the contract the baseline has to cover.
    """

    workflow = _workflow()
    draft = await workflow.load_draft(draft_id)
    current = draft.output
    if baseline_session_id is None:
        baseline_session_id = await asyncio.to_thread(
            resolve_planner_baseline_session_id,
            current.contract_id,
        )
    if current.status == "CONFIRMED":
        return await execute_planner_draft(
            draft_id,
            baseline_session_id=baseline_session_id,
        )
    if current.status != "READY_FOR_CONFIRMATION":
        raise PlannerDraftConflictError(
            "draft must be READY_FOR_CONFIRMATION before confirm"
        )

    from app.service.planner_execution_service import (
        validate_planner_draft_execution,
    )

    baseline_hash = await validate_planner_draft_execution(
        draft,
        baseline_session_id=baseline_session_id,
    )
    if current.input_source == "MANUAL_FORM":
        checked_session_id = draft.baseline.checked_baseline_session_id
        checked_hash = draft.baseline.checked_baseline_hash
        if checked_session_id != baseline_session_id or checked_hash != baseline_hash:
            raise PlannerDraftConflictError(
                "Finance baseline changed after manual check; check the form again"
            )
    bound_baseline = draft.baseline.model_copy(
        update={
            "execution_baseline_session_id": baseline_session_id,
            "execution_baseline_hash": baseline_hash,
        },
        deep=True,
    )
    confirmed = CrisisPlannerOutput(
        draft_id=current.draft_id,
        contract_id=current.contract_id,
        status="CONFIRMED",
        assistant_message=(
            "Đã xác nhận mapping; hệ thống sẽ tạo FinanceChange rồi chạy "
            "Risk/Decision trên package scenario."
        ),
        changes=current.changes,
        missing_fields=[],
        requires_confirmation=False,
        input_source=current.input_source,
    )
    await workflow.save_output(
        confirmed,
        expected_version=draft.version,
        baseline=bound_baseline,
    )
    return await execute_planner_draft(
        draft_id,
        baseline_session_id=baseline_session_id,
    )


async def execute_planner_draft(
    draft_id: str,
    *,
    baseline_session_id: int,
) -> PlannerScenarioExecutionResult:
    """Run the isolated post-confirmation Planner tool turn."""

    async with _planner_execution_lock(draft_id):
        draft = await _workflow().load_draft(draft_id)
        if draft.output.status != "CONFIRMED":
            raise PlannerDraftConflictError(
                "draft must be CONFIRMED before scenario execution"
            )
        from app.service.planner_execution_service import (
            find_existing_planner_execution,
        )

        existing = await find_existing_planner_execution(
            draft_id=draft_id,
            baseline_session_id=baseline_session_id,
        )
        if existing is not None:
            return existing
        return await run_planner_execution(
            draft_id=draft_id,
            baseline_session_id=baseline_session_id,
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
    "get_manual_planner_options",
    "check_manual_planner_draft",
    "load_planner_baseline",
    "load_planner_contract_candidates",
    "process_planner_chat",
    "process_planner_chat_with_metrics",
    "process_planner_message",
    "reset_planner_draft",
    "resolve_planner_baseline_session_id",
    "retrieve_planner_contract_candidates",
]
