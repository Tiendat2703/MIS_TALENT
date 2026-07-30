"""End-to-end Planner workflow with injected infrastructure dependencies."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, Callable
from uuid import uuid4

from app.Agent.plannerAgent import (
    PlannerAgentExecutionError,
    PlannerModelTelemetry,
    PlannerRunResult,
)
from app.schema.plannerAgent import (
    CrisisDraft,
    CrisisPlannerOutput,
    PlannerChatResponse,
    PlannerContractCandidate,
    PlannerContractBaseline,
    RoutedPlannerOutput,
)
from app.service.planner.catalog import ContractCatalogSnapshot
from app.service.planner.draft_rules import (
    apply_explicit_contract_identity,
    build_planner_output,
    normalize_candidate,
    resolve_change_targets,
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


@dataclass(frozen=True)
class PlannerWorkflow:
    """Coordinate one Planner use case without owning infrastructure."""

    run_bootstrap: Callable[..., Any]
    run_agent: Callable[..., Any]
    get_catalog: Callable[[], ContractCatalogSnapshot]
    retrieve_contracts: Callable[..., list[PlannerContractCandidate]]
    load_baseline: Callable[[str], Any]
    get_service_tier: Callable[[], str]
    timeout_seconds: Callable[[], float]
    session_factory: Callable[..., Any]
    store: Any
    logger: logging.Logger
    memory_message_limit: int = 12

    async def load_draft(self, draft_id: str) -> CrisisDraft:
        try:
            return await asyncio.to_thread(self.store.load_draft, draft_id)
        except self.store.PlannerStoreNotFoundError as exc:
            raise PlannerDraftNotFoundError(draft_id) from exc

    async def save_output(
        self,
        output: CrisisPlannerOutput,
        *,
        expected_version: int,
        baseline: PlannerContractBaseline | None = None,
    ) -> CrisisDraft:
        update_kwargs: dict[str, Any] = {
            "expected_version": expected_version,
        }
        if baseline is not None:
            update_kwargs["baseline"] = baseline
        try:
            return await asyncio.to_thread(
                self.store.update_draft,
                output,
                **update_kwargs,
            )
        except self.store.PlannerStoreNotFoundError as exc:
            raise PlannerDraftNotFoundError(output.draft_id) from exc
        except self.store.PlannerStoreConflictError as exc:
            raise PlannerDraftConflictError(
                "Draft đã được cập nhật bởi một request khác; "
                "hãy gửi lại nội dung."
            ) from exc

    @staticmethod
    def _unpack_run(
        result: PlannerRunResult | RoutedPlannerOutput,
    ) -> tuple[RoutedPlannerOutput, PlannerModelTelemetry]:
        if isinstance(result, PlannerRunResult):
            return result.output, result.telemetry
        return (
            RoutedPlannerOutput.model_validate(result),
            PlannerModelTelemetry(),
        )

    async def _run_bootstrap_turn(
        self,
        message: str,
        *,
        draft_id: str,
        metrics: PlannerRequestMetrics,
    ) -> tuple[RoutedPlannerOutput, list[PlannerContractCandidate]]:
        catalog_started = perf_counter()
        catalog = await asyncio.to_thread(self.get_catalog)
        metrics.catalog_ms = (perf_counter() - catalog_started) * 1_000
        contracts = list(catalog.contracts)
        metrics.contracts_total = len(contracts)
        if not contracts:
            raise PlannerContractNotFoundError(
                "Không có hợp đồng nào để Planner đối chiếu."
            )

        retrieval_started = perf_counter()
        prompt_contracts = self.retrieve_contracts(message, catalog)
        metrics.retrieval_ms = (
            perf_counter() - retrieval_started
        ) * 1_000
        metrics.contracts_sent = len(prompt_contracts)

        model_started = perf_counter()
        try:
            raw_result = await asyncio.wait_for(
                self.run_bootstrap(
                    message,
                    draft_id=draft_id,
                    contracts=prompt_contracts,
                ),
                timeout=self.timeout_seconds(),
            )
        except TimeoutError as exc:
            raise PlannerAgentTimeoutError(
                "Planner vượt quá thời gian xử lý cho phép."
            ) from exc
        finally:
            metrics.model_ms = (perf_counter() - model_started) * 1_000
            self.logger.info(
                "[PLANNER] draft=%s phase=bootstrap catalog_ms=%.0f "
                "retrieval_ms=%.0f model_ms=%.0f candidates=%d/%d",
                draft_id,
                metrics.catalog_ms,
                metrics.retrieval_ms,
                metrics.model_ms,
                len(prompt_contracts),
                len(contracts),
            )

        routed, telemetry = self._unpack_run(raw_result)
        metrics.absorb_model_telemetry(telemetry)
        return routed, contracts

    async def _persist_bootstrap_contract(
        self,
        message: str,
        *,
        draft_id: str,
        routed: RoutedPlannerOutput,
        contracts: list[PlannerContractCandidate],
        metrics: PlannerRequestMetrics,
    ) -> CrisisPlannerOutput:
        payload = routed.contract_payload
        if payload is None or payload.contract_id is None:
            raise ValueError(routed.assistant_message)

        source_text = (payload.contract_source_text or "").strip()
        if (
            payload.contract_confidence < 0.7
            or source_text.casefold() not in message.casefold()
        ):
            raise ValueError(
                "Tôi chưa xác định chắc chắn hợp đồng; bạn có thể nêu mã, "
                "tên khách hàng hoặc mô tả hợp đồng cụ thể hơn không?"
            )

        allowed_contracts = {
            candidate.contract_id.casefold(): candidate.contract_id
            for candidate in contracts
        }
        contract_id = allowed_contracts.get(payload.contract_id.casefold())
        if contract_id is None:
            raise PlannerContractNotFoundError(
                "Planner đã trả một hợp đồng ngoài danh sách cho phép: "
                f"{payload.contract_id}."
            )

        persist_started = perf_counter()
        baseline = await asyncio.to_thread(self.load_baseline, contract_id)
        empty = CrisisPlannerOutput(
            draft_id=draft_id,
            contract_id=baseline.contract_id,
            status="COLLECTING",
            assistant_message="Đang phân tích Crisis Card.",
            changes=[],
            missing_fields=[],
            requires_confirmation=False,
        )
        output = resolve_change_targets(
            normalize_candidate(
                empty,
                build_planner_output(
                    draft_id=draft_id,
                    contract_id=baseline.contract_id,
                    payload=payload,
                    assistant_message=routed.assistant_message,
                ),
            ),
            baseline,
        )
        now = datetime.now(UTC)
        draft = CrisisDraft(
            output=output,
            baseline=baseline,
            version=0,
            created_at=now,
            updated_at=now,
        )
        try:
            persisted = await asyncio.to_thread(
                self.store.create_draft_with_session_items,
                draft,
                [
                    {"role": "user", "content": message},
                    {
                        "role": "assistant",
                        "content": output.assistant_message,
                    },
                ],
            )
            metrics.persist_ms = (
                perf_counter() - persist_started
            ) * 1_000
            self.logger.info(
                "[PLANNER] draft=%s phase=persist persist_ms=%.0f",
                draft_id,
                metrics.persist_ms,
            )
            return persisted.output
        except Exception:
            try:
                await asyncio.to_thread(self.store.delete_draft, draft_id)
            except Exception:
                self.logger.exception(
                    "[PLANNER] cleanup failed for draft=%s",
                    draft_id,
                )
            raise

    async def _process_loaded_draft(
        self,
        draft: CrisisDraft,
        message: str,
        *,
        metrics: PlannerRequestMetrics,
    ) -> PlannerChatResponse:
        draft_id = draft.output.draft_id
        current = draft.output
        if current.status == "CONFIRMED":
            raise PlannerDraftConflictError(
                "confirmed drafts cannot receive messages"
            )

        model_started = perf_counter()
        try:
            raw_result = await asyncio.wait_for(
                self.run_agent(
                    message,
                    current_draft=current,
                    session=self.session_factory(
                        draft_id,
                        limit=self.memory_message_limit,
                    ),
                ),
                timeout=self.timeout_seconds(),
            )
        except TimeoutError as exc:
            raise PlannerAgentTimeoutError(
                "Planner vượt quá thời gian xử lý cho phép."
            ) from exc
        finally:
            metrics.model_ms = (perf_counter() - model_started) * 1_000
            self.logger.info(
                "[PLANNER] draft=%s phase=follow_up model_ms=%.0f",
                draft_id,
                metrics.model_ms,
            )

        routed, telemetry = self._unpack_run(raw_result)
        metrics.absorb_model_telemetry(telemetry)
        if routed.intent == "GENERAL":
            return PlannerChatResponse(
                intent="GENERAL",
                assistant_message=routed.assistant_message,
                draft=current,
            )

        payload = routed.contract_payload
        if payload is None or payload.contract_id is None:
            raise PlannerAgentExecutionError(
                "Planner không trả đủ contract payload cho lượt cập nhật."
            )
        if payload.contract_id.casefold() != current.contract_id.casefold():
            raise PlannerDraftConflictError(
                f"Draft này thuộc {current.contract_id}; "
                f"hãy tạo bản nháp mới cho {payload.contract_id}."
            )

        candidate = build_planner_output(
            draft_id=current.draft_id,
            contract_id=current.contract_id,
            payload=payload,
            assistant_message=routed.assistant_message,
        )
        normalized = resolve_change_targets(
            normalize_candidate(current, candidate),
            draft.baseline,
        )
        persist_started = perf_counter()
        persisted = await self.save_output(
            normalized,
            expected_version=draft.version,
        )
        metrics.persist_ms = (perf_counter() - persist_started) * 1_000
        self.logger.info(
            "[PLANNER] draft=%s phase=follow_up persist_ms=%.0f",
            draft_id,
            metrics.persist_ms,
        )
        return PlannerChatResponse(
            intent="CONTRACT",
            assistant_message=persisted.output.assistant_message,
            draft=persisted.output,
        )

    async def process_chat_with_metrics(
        self,
        message: str,
        *,
        draft_id: str | None = None,
    ) -> PlannerChatExecution:
        total_started = perf_counter()
        metrics = PlannerRequestMetrics(
            route="follow_up" if draft_id is not None else "bootstrap",
            service_tier=self.get_service_tier(),
        )
        try:
            response = await self._dispatch(
                message,
                draft_id=draft_id,
                metrics=metrics,
            )
            metrics.success = True
            return PlannerChatExecution(response=response, metrics=metrics)
        except Exception as exc:
            metrics.error_type = type(exc).__name__
            raise
        finally:
            metrics.total_ms = (perf_counter() - total_started) * 1_000
            self.logger.info(
                "[PLANNER_METRICS] %s",
                json.dumps(
                    metrics.as_log_data(),
                    ensure_ascii=True,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
            )

    async def _dispatch(
        self,
        message: str,
        *,
        draft_id: str | None,
        metrics: PlannerRequestMetrics,
    ) -> PlannerChatResponse:
        if draft_id is not None:
            return await self._process_loaded_draft(
                await self.load_draft(draft_id),
                message,
                metrics=metrics,
            )

        new_draft_id = f"crisis-{uuid4().hex}"
        routed, contracts = await self._run_bootstrap_turn(
            message,
            draft_id=new_draft_id,
            metrics=metrics,
        )
        routed = apply_explicit_contract_identity(
            message,
            routed,
            contracts,
        )
        if routed.intent == "GENERAL":
            return PlannerChatResponse(
                intent="GENERAL",
                assistant_message=routed.assistant_message,
                draft=None,
            )

        payload = routed.contract_payload
        if payload is None:
            raise PlannerAgentExecutionError(
                "Planner không trả contract payload cho Crisis Card."
            )
        if payload.contract_id is None:
            return PlannerChatResponse(
                intent="CONTRACT",
                assistant_message=routed.assistant_message,
                draft=None,
            )

        output = await self._persist_bootstrap_contract(
            message,
            draft_id=new_draft_id,
            routed=routed,
            contracts=contracts,
            metrics=metrics,
        )
        return PlannerChatResponse(
            intent="CONTRACT",
            assistant_message=output.assistant_message,
            draft=output,
        )


__all__ = ["PlannerWorkflow"]
