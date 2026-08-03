"""Contract, memory, API, and isolation tests for the Crisis Planner."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime
from itertools import combinations
from types import SimpleNamespace

from agents import OpenAIResponsesModel, Runner
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from pydantic import ValidationError
import pytest

from app.Agent import config as agent_config
from app.Agent import plannerAgent as planner_agent
from app.Agent.plannerAgent import PlannerModelTelemetry, PlannerRunResult
from app.api import app
from app.database import planner_store
from app.schema.plannerAgent import (
    CrisisChange,
    CrisisDraft,
    CrisisPlannerOutput,
    PlannerContractBaseline,
    PlannerContractCandidate,
    PlannerContractPayload,
    PlannerInvoiceBaseline,
    PlannerOrderBaseline,
    PlannerScenarioExecutionResult,
    RoutedPlannerOutput,
)
from app.service import (
    finance_completeness_service,
    planner_execution_service,
    planner_service,
)
from app.service.planner.catalog import build_contract_catalog_snapshot
from app.service.planner.draft_rules import (
    normalize_candidate,
    resolve_change_targets,
)
from app.service.planner_session import SupabasePlannerSession

client = TestClient(app)

_CHANGE_DATA = {
    "deadline": {
        "operation": "DELAY_BY",
        "value": 10,
        "unit": "DAYS",
        "scope": "REMAINING_ORDERS",
    },
    "cost": {
        "operation": "INCREASE_BY",
        "value": 15,
        "unit": "PERCENT",
        "scope": "REMAINING_ORDERS",
    },
    "payment": {
        "operation": "DELAY_BY",
        "value": 30,
        "unit": "DAYS",
        "scope": "UNPAID_INVOICES",
    },
    "finance_condition": {
        "operation": "INCREASE_BY",
        "value": 5,
        "unit": "PERCENTAGE_POINTS",
        "scope": "BANK_PRODUCT",
        "target_field": "collateral_ratio",
    },
}


@pytest.fixture(autouse=True)
def fake_planner_persistence(monkeypatch):
    """Keep service tests deterministic without touching the remote database."""

    drafts: dict[str, CrisisDraft] = {}
    messages: dict[str, list[dict]] = defaultdict(list)

    def create_draft(draft: CrisisDraft) -> CrisisDraft:
        if draft.output.draft_id in drafts:
            raise RuntimeError("duplicate draft")
        drafts[draft.output.draft_id] = draft.model_copy(deep=True)
        return drafts[draft.output.draft_id].model_copy(deep=True)

    def load_draft(draft_id: str) -> CrisisDraft:
        try:
            return drafts[draft_id].model_copy(deep=True)
        except KeyError as exc:
            raise planner_store.PlannerStoreNotFoundError(draft_id) from exc

    def update_draft(
        output: CrisisPlannerOutput,
        *,
        expected_version: int,
        baseline: PlannerContractBaseline | None = None,
    ) -> CrisisDraft:
        current = load_draft(output.draft_id)
        if current.version != expected_version:
            raise planner_store.PlannerStoreConflictError(output.draft_id)
        updated = current.model_copy(
            update={
                "output": output.model_copy(deep=True),
                "baseline": (
                    baseline.model_copy(deep=True)
                    if baseline is not None
                    else current.baseline
                ),
                "version": current.version + 1,
                "updated_at": datetime.now(UTC),
            },
            deep=True,
        )
        drafts[output.draft_id] = updated
        return updated.model_copy(deep=True)

    def delete_draft(draft_id: str) -> None:
        if drafts.pop(draft_id, None) is None:
            raise planner_store.PlannerStoreNotFoundError(draft_id)
        messages.pop(draft_id, None)

    def get_session_items(
        draft_id: str,
        *,
        limit: int | None,
    ) -> list[dict]:
        items = messages[draft_id]
        selected = items if limit is None else items[-limit:] if limit > 0 else []
        return [dict(item) for item in selected]

    def add_session_items(
        draft_id: str,
        items: list[dict],
        *,
        max_items: int = 12,
    ) -> None:
        if draft_id not in drafts:
            raise planner_store.PlannerStoreNotFoundError(draft_id)
        messages[draft_id].extend(dict(item) for item in items)
        messages[draft_id] = messages[draft_id][-max_items:]

    def create_draft_with_session_items(
        draft: CrisisDraft,
        items: list[dict],
    ) -> CrisisDraft:
        created = create_draft(draft)
        add_session_items(created.output.draft_id, items)
        return created

    def pop_session_item(draft_id: str) -> dict | None:
        return messages[draft_id].pop() if messages[draft_id] else None

    def clear_session(draft_id: str) -> None:
        messages[draft_id].clear()

    monkeypatch.setattr(
        planner_store,
        "create_draft_with_session_items",
        create_draft_with_session_items,
    )
    monkeypatch.setattr(planner_store, "load_draft", load_draft)
    monkeypatch.setattr(planner_store, "update_draft", update_draft)
    monkeypatch.setattr(planner_store, "delete_draft", delete_draft)
    monkeypatch.setattr(planner_store, "get_session_items", get_session_items)
    monkeypatch.setattr(planner_store, "add_session_items", add_session_items)
    monkeypatch.setattr(planner_store, "pop_session_item", pop_session_item)
    monkeypatch.setattr(planner_store, "clear_session", clear_session)
    monkeypatch.setattr(planner_service, "_contract_catalog_cache", None)
    monkeypatch.setattr(
        planner_service,
        "load_planner_contract_candidates",
        lambda: [
            PlannerContractCandidate(
                contract_id="CON-004",
                customer_id="CUS-005",
                customer_name="Liên hiệp HTX Xanh",
                description="20-province cooperative network rollout",
            ),
            PlannerContractCandidate(
                contract_id="CON-025",
                customer_id="CUS-004",
                customer_name="Khách hàng demo",
                description="Hợp đồng demo",
            ),
            PlannerContractCandidate(
                contract_id="CON-026",
                customer_id="CUS-006",
                customer_name="Khách hàng thứ hai",
                description="Hợp đồng thứ hai",
            ),
        ],
    )

    async def default_bootstrap(message, *, draft_id, contracts):
        lowered = message.casefold()
        contract_id = (
            "CON-026"
            if "026" in lowered
            else "CON-004"
            if "004" in lowered or "htx xanh" in lowered
            else "CON-025"
        )
        changes: list[CrisisChange] = []
        if "trễ" in lowered or "tiến độ" in lowered:
            changes.append(_change("deadline", "change-1"))
        if "chi phí" in lowered:
            changes.append(_change("cost", f"change-{len(changes) + 1}"))
        return RoutedPlannerOutput(
            intent="CONTRACT",
            assistant_message="Đã nhận diện hợp đồng và lập mapping.",
            contract_payload=PlannerContractPayload(
                contract_id=contract_id,
                contract_match_basis="EXACT_ID",
                contract_source_text=contract_id,
                contract_confidence=0.99,
                changes=changes,
                missing_fields=[],
            ),
        )

    monkeypatch.setattr(
        planner_service,
        "run_planner_bootstrap",
        default_bootstrap,
    )


def _change(category: str, change_id: str = "change-1", **overrides) -> CrisisChange:
    payload = {
        "change_id": change_id,
        "category": category,
        **_CHANGE_DATA[category],
        "source_text": f"thay đổi {category}",
        "confidence": 0.95,
        **overrides,
    }
    return CrisisChange.model_validate(payload)


def _scenario_result(
    draft_id: str,
    baseline_session_id: int = 82,
) -> PlannerScenarioExecutionResult:
    return PlannerScenarioExecutionResult(
        draft_id=draft_id,
        scenario_id="CRISIS-PLN-TEST",
        baseline_session_id=baseline_session_id,
        graph_id=f"CALC-RUN-{baseline_session_id}",
        calculators_run=["margin_analysis", "liquidity_funding"],
        status="COMPLETE",
    )


def _ready_output(
    current: CrisisPlannerOutput,
    changes: list[CrisisChange],
    *,
    message: str = "Đã ghi nhận thay đổi; vui lòng xác nhận.",
) -> RoutedPlannerOutput:
    return RoutedPlannerOutput(
        intent="CONTRACT",
        assistant_message=message,
        contract_payload=PlannerContractPayload(
            contract_id=current.contract_id,
            contract_match_basis="CURRENT_DRAFT",
            contract_source_text=None,
            contract_confidence=1,
            changes=changes,
            missing_fields=[],
        ),
    )


def test_exact_contract_id_allows_missing_model_source_text() -> None:
    payload = PlannerContractPayload(
        contract_id="CON-004",
        contract_match_basis="EXACT_ID",
        contract_source_text=None,
        contract_confidence=1,
        changes=[_change("cost")],
        missing_fields=[],
    )

    assert payload.contract_id == "CON-004"


def _baseline(contract_id: str = "CON-025") -> PlannerContractBaseline:
    return PlannerContractBaseline(
        contract_id=contract_id,
        description="Hợp đồng demo",
        customer_id="CUS-004",
        contract_value=10_000_000_000,
        orders=[PlannerOrderBaseline(order_id="ORD-001")],
        invoices=[
            PlannerInvoiceBaseline(
                invoice_id="INV-001",
                order_id="ORD-001",
            )
        ],
    )


@pytest.mark.parametrize("category", list(_CHANGE_DATA))
def test_schema_accepts_each_single_change_category(category: str) -> None:
    output = CrisisPlannerOutput(
        draft_id="draft-single",
        contract_id="CON-025",
        status="READY_FOR_CONFIRMATION",
        assistant_message="Sẵn sàng xác nhận.",
        changes=[_change(category)],
        missing_fields=[],
        requires_confirmation=True,
    )

    assert output.changes[0].category == category


@pytest.mark.parametrize(
    ("first", "second"),
    list(combinations(_CHANGE_DATA, 2)),
)
def test_schema_accepts_all_six_two_change_combinations(
    first: str,
    second: str,
) -> None:
    output = CrisisPlannerOutput(
        draft_id="draft-pair",
        contract_id="CON-025",
        status="READY_FOR_CONFIRMATION",
        assistant_message="Sẵn sàng xác nhận.",
        changes=[
            _change(first, "change-1"),
            _change(second, "change-2"),
        ],
        missing_fields=[],
        requires_confirmation=True,
    )

    assert [change.category for change in output.changes] == [first, second]


def test_schema_accepts_unbounded_repeated_categories_and_rejects_duplicate_ids() -> None:
    with pytest.raises(ValidationError):
        CrisisPlannerOutput(
            draft_id="draft-three",
            contract_id="CON-025",
            status="READY_FOR_CONFIRMATION",
            assistant_message="Không hợp lệ.",
                changes=[
                    _change("deadline", "change-1"),
                    _change("cost", "change-2"),
                    _change("payment", "change-2"),
            ],
            missing_fields=[],
            requires_confirmation=True,
        )

    output = CrisisPlannerOutput(
        draft_id="draft-unbounded",
        contract_id="CON-025",
        status="READY_FOR_CONFIRMATION",
        assistant_message="Hợp lệ.",
        changes=[
            _change("deadline", "change-1"),
            _change("cost", "change-2"),
            _change("payment", "change-3"),
            _change("payment", "change-4"),
        ],
        missing_fields=[],
        requires_confirmation=True,
    )
    assert [change.change_id for change in output.changes] == [
        "change-1",
        "change-2",
        "change-3",
        "change-4",
    ]

    with pytest.raises(ValidationError):
        _change("cost", unit="DAYS")


def test_schema_rejects_out_of_scope_category_and_accepts_one_short_question() -> None:
    with pytest.raises(ValidationError):
        CrisisChange.model_validate(
            {
                "change_id": "change-1",
                "category": "headcount",
                "operation": "SET",
                "value": 10,
                "unit": "TEXT",
                "scope": "CONTRACT",
                "source_text": "tăng nhân sự",
                "confidence": 0.9,
            }
        )

    clarification = CrisisPlannerOutput(
        draft_id="draft-ambiguous",
        contract_id="CON-025",
        status="NEEDS_CLARIFICATION",
        assistant_message="Chi phí tăng theo VND hay phần trăm?",
        changes=[],
        missing_fields=["cost.unit"],
        requires_confirmation=False,
    )
    assert clarification.assistant_message.count("?") == 1


def test_planner_model_settings_omit_tool_parameters_without_tools(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        agent_config,
        "get_openai_client",
        lambda: AsyncOpenAI(api_key="test"),
    )

    agent = planner_agent.build_planner_agent()
    assert isinstance(agent.model, OpenAIResponsesModel)
    assert agent.model.model == agent_config.OPENAI_MODEL
    assert agent.tools == []
    assert agent.model_settings.tool_choice is None
    assert agent.model_settings.parallel_tool_calls is None
    # The configured GPT-5 model rejects `temperature` outright (HTTP 400).
    assert agent.model_settings.temperature is None
    assert agent.model_settings.max_tokens == 2000
    assert agent.model_settings.extra_args["service_tier"] == "default"
    assert agent.model_settings.extra_args["prompt_cache_key"].startswith(
        "crisis-planner:"
    )


def test_planner_execution_uses_responses_api_and_shared_model(monkeypatch) -> None:
    monkeypatch.setattr(
        agent_config,
        "get_openai_client",
        lambda: AsyncOpenAI(api_key="test"),
    )

    agent = planner_agent.build_planner_execution_agent()

    assert isinstance(agent.model, OpenAIResponsesModel)
    assert agent.model.model == agent_config.OPENAI_MODEL
    assert agent.model_settings.max_tokens == 300
    assert agent.model_settings.parallel_tool_calls is False
    assert agent.model_settings.reasoning is None


def test_planner_priority_and_token_settings_are_isolated(monkeypatch) -> None:
    monkeypatch.setattr(
        agent_config,
        "get_openai_client",
        lambda: AsyncOpenAI(api_key="test"),
    )
    monkeypatch.setenv("PLANNER_SERVICE_TIER", "priority")
    monkeypatch.setenv("PLANNER_MAX_OUTPUT_TOKENS", "500")

    agent = planner_agent.build_planner_agent()

    assert agent.model_settings.max_tokens == 500
    assert agent.model_settings.extra_args["service_tier"] == "priority"


@pytest.mark.asyncio
async def test_execution_agent_returns_authoritative_tool_result(
    monkeypatch,
) -> None:
    expected = _scenario_result("draft-001", 82)
    hallucinated = expected.model_copy(
        update={
            "scenario_id": "CRISIS-PLN-HALLUCINATED",
            "graph_id": "WRONG-GRAPH",
        }
    )

    async def fake_run(_agent, *, input, context, max_turns):
        assert input
        assert max_turns == 3
        context.tool_calls = 1
        context.tool_result = expected
        return SimpleNamespace(final_output=hallucinated)

    monkeypatch.setattr(Runner, "run", fake_run)
    monkeypatch.setattr(
        planner_agent,
        "get_planner_execution_agent",
        lambda: object(),
    )

    result = await planner_agent.run_planner_execution(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    assert result == expected


@pytest.mark.asyncio
async def test_execution_agent_keeps_committed_tool_result_if_runner_fails(
    monkeypatch,
) -> None:
    expected = _scenario_result("draft-001", 82)

    async def fake_run(_agent, *, input, context, max_turns):
        assert input
        assert max_turns == 3
        context.tool_calls = 1
        context.tool_result = expected
        raise RuntimeError("model failed after the tool completed")

    monkeypatch.setattr(Runner, "run", fake_run)
    monkeypatch.setattr(
        planner_agent,
        "get_planner_execution_agent",
        lambda: object(),
    )

    result = await planner_agent.run_planner_execution(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    assert result == expected


@pytest.mark.asyncio
async def test_general_chat_does_not_create_a_draft(monkeypatch) -> None:
    async def general_run(message, *, draft_id, contracts):
        return RoutedPlannerOutput(
            intent="GENERAL",
            assistant_message="Xin chào! Hãy mô tả Crisis Card của bạn.",
            contract_payload=None,
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", general_run)

    response = await planner_service.process_planner_chat("hello")

    assert response.intent == "GENERAL"
    assert response.draft is None
    with pytest.raises(ValueError, match="Crisis Card"):
        await planner_service.create_planner_draft("hello")


@pytest.mark.asyncio
async def test_chat_execution_captures_model_telemetry(monkeypatch) -> None:
    async def general_run(message, *, draft_id, contracts):
        return PlannerRunResult(
            output=RoutedPlannerOutput(
                intent="GENERAL",
                assistant_message="Xin chào! Hãy mô tả Crisis Card.",
                contract_payload=None,
            ),
            telemetry=PlannerModelTelemetry(
                request_id="req-planner",
                input_tokens=1_200,
                cached_input_tokens=1_024,
                output_tokens=24,
            ),
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", general_run)

    execution = await planner_service.process_planner_chat_with_metrics("hello")

    assert execution.response.intent == "GENERAL"
    assert execution.metrics.success is True
    assert execution.metrics.request_id == "req-planner"
    assert execution.metrics.input_tokens == 1_200
    assert execution.metrics.cached_input_tokens == 1_024
    assert execution.metrics.output_tokens == 24
    assert execution.metrics.contracts_total == 3
    assert execution.metrics.contracts_sent == 0
    assert "model;dur=" in execution.metrics.server_timing()


@pytest.mark.asyncio
async def test_contract_without_identity_returns_clarification_without_draft(
    monkeypatch,
) -> None:
    async def incomplete_run(message, *, draft_id, contracts):
        return RoutedPlannerOutput(
            intent="CONTRACT",
            assistant_message="Bạn muốn áp dụng cho hợp đồng nào?",
            contract_payload=PlannerContractPayload(
                contract_id=None,
                contract_match_basis="AMBIGUOUS",
                contract_source_text=None,
                contract_confidence=0.3,
                changes=[_change("cost")],
                missing_fields=["contract_id"],
            ),
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", incomplete_run)

    response = await planner_service.process_planner_chat("Chi phí tăng 15%.")

    assert response.intent == "CONTRACT"
    assert response.draft is None
    assert response.assistant_message.count("?") == 1


@pytest.mark.asyncio
async def test_exact_contract_id_is_authoritative_and_is_not_reconfirmed(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        planner_service,
        "load_planner_baseline",
        lambda contract_id: _baseline(contract_id),
    )

    async def uncertain_run(message, *, draft_id, contracts):
        return RoutedPlannerOutput(
            intent="CONTRACT",
            assistant_message=(
                "Tôi cần biết chính xác hợp đồng nào. Có phải CON-004 không?"
            ),
            contract_payload=PlannerContractPayload(
                contract_id=None,
                contract_match_basis="AMBIGUOUS",
                contract_source_text=None,
                contract_confidence=0.4,
                changes=[
                    _change("deadline", "change-1", value=15),
                    _change("cost", "change-2", value=18),
                ],
                missing_fields=["contract_id"],
            ),
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", uncertain_run)
    response = await planner_service.process_planner_chat(
        "Hợp đồng CON-004 bị chậm 15 ngày và chi phí tăng 18%."
    )

    assert response.intent == "CONTRACT"
    assert response.draft is not None
    assert response.draft.contract_id == "CON-004"
    assert [change.category for change in response.draft.changes] == [
        "deadline",
        "cost",
    ]
    assert response.draft.missing_fields == []
    assert "Có phải" not in response.assistant_message
    assert response.assistant_message == (
        "Đã xác định CON-004 và lập 2 thay đổi; "
        "vui lòng kiểm tra trước khi xác nhận."
    )


@pytest.mark.asyncio
async def test_general_followup_keeps_canonical_draft_unchanged(monkeypatch) -> None:
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)
    draft = await planner_service.create_planner_draft(
        "Hợp đồng CON-025 có chi phí tăng 15%."
    )

    async def general_run(message, *, current_draft, session):
        return RoutedPlannerOutput(
            intent="GENERAL",
            assistant_message="Xin chào! Bạn có thể tiếp tục bổ sung Crisis Card.",
            contract_payload=None,
        )

    monkeypatch.setattr(planner_service, "run_planner_agent", general_run)
    response = await planner_service.process_planner_chat(
        "hello",
        draft_id=draft.draft_id,
    )

    assert response.intent == "GENERAL"
    assert response.draft == draft
    assert await planner_service.get_planner_draft(draft.draft_id) == draft


def test_contract_catalog_cache_reuses_snapshot(monkeypatch) -> None:
    calls = 0

    def load_once():
        nonlocal calls
        calls += 1
        return [PlannerContractCandidate(contract_id="CON-025")]

    monkeypatch.setenv("PLANNER_CATALOG_TTL_SECONDS", "300")
    monkeypatch.setattr(planner_service, "load_planner_contract_candidates", load_once)

    first = list(planner_service.get_cached_planner_contract_catalog().contracts)
    second = list(planner_service.get_cached_planner_contract_catalog().contracts)
    planner_service.clear_planner_contract_catalog_cache()
    third = list(planner_service.get_cached_planner_contract_catalog().contracts)

    assert first == second == third
    assert calls == 2


def test_catalog_retrieval_is_data_driven_and_limited_to_top_k() -> None:
    contracts = [
        PlannerContractCandidate(
            contract_id=f"CON-{index:03d}",
            customer_name=f"Khách hàng {index}",
            description=description,
        )
        for index, description in enumerate(
            [
                "chuỗi bán lẻ miền bắc",
                "kho lạnh thủy sản",
                "năng lượng mặt trời đồng bằng",
                "vận tải đường bộ",
                "phân phối dược phẩm",
            ],
            start=1,
        )
    ]
    catalog = build_contract_catalog_snapshot(contracts)

    selected = planner_service.retrieve_planner_contract_candidates(
        "Khủng hoảng của dự án năng lượng mặt trời đồng bằng.",
        catalog,
        top_k=3,
    )

    assert len(selected) <= 3
    assert selected[0].contract_id == "CON-003"
    assert (
        planner_service.retrieve_planner_contract_candidates(
            "hello",
            catalog,
            top_k=3,
        )
        == []
    )


def test_catalog_retrieval_normalizes_accents_and_prioritizes_exact_id() -> None:
    contracts = [
        PlannerContractCandidate(
            contract_id="CON-004",
            customer_name="Công ty Năng Lượng Xanh",
            description="Triển khai điện mặt trời",
        ),
        PlannerContractCandidate(
            contract_id="CON-099",
            customer_name="Khách hàng khác",
            description="Dịch vụ vận tải",
        ),
    ]
    catalog = build_contract_catalog_snapshot(contracts)

    semantic = planner_service.retrieve_planner_contract_candidates(
        "cong ty nang luong xanh thay đổi chi phí",
        catalog,
        top_k=1,
    )
    exact = planner_service.retrieve_planner_contract_candidates(
        "Hợp đồng CON-099 thay đổi thời hạn.",
        catalog,
        top_k=1,
    )

    assert semantic[0].contract_id == "CON-004"
    assert exact[0].contract_id == "CON-099"


def test_backend_marks_complete_changes_ready_even_if_model_requests_clarification() -> None:
    current = CrisisPlannerOutput(
        draft_id="draft-normalize",
        contract_id="CON-004",
        status="COLLECTING",
        assistant_message="Đang phân tích.",
        changes=[],
        missing_fields=[],
        requires_confirmation=False,
    )
    candidate = CrisisPlannerOutput(
        draft_id=current.draft_id,
        contract_id=current.contract_id,
        status="NEEDS_CLARIFICATION",
        assistant_message="Bạn muốn xử lý thay đổi nào trước?",
        changes=[
            _change("deadline", "change-1"),
            _change("cost", "change-2"),
        ],
        missing_fields=[],
        requires_confirmation=False,
    )

    normalized = normalize_candidate(current, candidate)

    assert normalized.status == "READY_FOR_CONFIRMATION"
    assert normalized.requires_confirmation is True
    assert normalized.missing_fields == []


def test_specific_scope_requires_and_validates_target_record_ids() -> None:
    with pytest.raises(ValidationError, match="target_record_id"):
        _change("deadline", scope="SPECIFIC_ORDERS")

    output = CrisisPlannerOutput(
        draft_id="draft-specific",
        contract_id="CON-025",
        status="READY_FOR_CONFIRMATION",
        assistant_message="Kiểm tra thay đổi.",
        changes=[
            _change(
                "deadline",
                scope="SPECIFIC_ORDERS",
                target_record_ids=["ord-001"],
            )
        ],
        missing_fields=[],
        requires_confirmation=True,
    )
    resolved = resolve_change_targets(output, _baseline("CON-025"))

    assert resolved.changes[0].target_record_ids == ["ORD-001"]

    invalid = output.model_copy(
        update={
            "changes": [
                _change(
                    "deadline",
                    scope="SPECIFIC_ORDERS",
                    target_record_ids=["ORD-999"],
                )
            ]
        }
    )
    with pytest.raises(ValueError, match="ORD-999"):
        resolve_change_targets(invalid, _baseline("CON-025"))


@pytest.mark.asyncio
async def test_multiturn_add_and_correction_preserve_change_identity(
    monkeypatch,
) -> None:
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)
    calls: list[tuple[str, CrisisPlannerOutput, SupabasePlannerSession]] = []

    async def fake_run(message, *, current_draft, session):
        calls.append((message, current_draft, session))
        if len(calls) == 1:
            return _ready_output(current_draft, [_change("payment", "change-1")])
        return _ready_output(
            current_draft,
            [_change("cost", "change-2", value=22)],
        )

    monkeypatch.setattr(planner_service, "run_planner_agent", fake_run)
    first = await planner_service.create_planner_draft(
        "Hợp đồng CON-025 có chi phí tăng 15%.",
    )
    second = await planner_service.process_planner_message(
        first.draft_id,
        "Thanh toán chậm 30 ngày.",
    )
    corrected = await planner_service.process_planner_message(
        first.draft_id,
        "Sửa chi phí thành tăng 22%.",
    )

    assert [change.category for change in first.changes] == ["cost"]
    assert [(c.change_id, c.category) for c in second.changes] == [
        ("change-1", "cost"),
        ("change-2", "payment"),
    ]
    assert corrected.changes[0].change_id == "change-1"
    assert corrected.changes[0].value == 22
    assert corrected.changes[1].category == "payment"
    assert len(calls) == 2
    assert all(call[2].session_id == first.draft_id for call in calls)
    assert all(call[2].session_settings.limit == 12 for call in calls)

    async def validate(*_args, **_kwargs):
        return "test-baseline-hash"

    async def find_existing(**_kwargs):
        return None

    async def execute(*, draft_id, baseline_session_id):
        return _scenario_result(draft_id, baseline_session_id)

    monkeypatch.setattr(
        planner_execution_service,
        "validate_planner_draft_execution",
        validate,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "find_existing_planner_execution",
        find_existing,
    )
    monkeypatch.setattr(planner_service, "run_planner_execution", execute)

    confirmed = await planner_service.confirm_planner_draft(
        first.draft_id,
        baseline_session_id=82,
    )
    assert confirmed.status == "COMPLETE"
    confirmed_draft = await planner_service.get_planner_draft(first.draft_id)
    assert confirmed_draft.status == "CONFIRMED"
    assert "chạy Risk/Decision" in confirmed_draft.assistant_message
    with pytest.raises(planner_service.PlannerDraftConflictError):
        await planner_service.process_planner_message(first.draft_id, "Thêm nữa")


@pytest.mark.asyncio
async def test_confirm_auto_calls_execution_once_and_retry_reuses_scenario(
    monkeypatch,
) -> None:
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)
    draft = await planner_service.create_planner_draft(
        "Hợp đồng CON-025 có chi phí tăng 15%.",
    )
    executions: list[PlannerScenarioExecutionResult] = []

    async def validate(*_args, **_kwargs):
        return "test-baseline-hash"

    async def find_existing(*, draft_id, baseline_session_id):
        return executions[0] if executions else None

    async def execute(*, draft_id, baseline_session_id):
        result = _scenario_result(draft_id, baseline_session_id)
        executions.append(result)
        return result

    monkeypatch.setattr(
        planner_execution_service,
        "validate_planner_draft_execution",
        validate,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "find_existing_planner_execution",
        find_existing,
    )
    monkeypatch.setattr(planner_service, "run_planner_execution", execute)

    first = await planner_service.confirm_planner_draft(
        draft.draft_id,
        baseline_session_id=82,
    )
    persisted = planner_store.load_draft(draft.draft_id)
    retried = await planner_service.confirm_planner_draft(
        draft.draft_id,
        baseline_session_id=82,
    )

    assert retried == first
    assert len(executions) == 1
    assert persisted.baseline.execution_baseline_session_id == 82
    assert persisted.baseline.execution_baseline_hash == "test-baseline-hash"


@pytest.mark.asyncio
async def test_concurrent_execute_calls_agent_only_once(monkeypatch) -> None:
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)
    created = await planner_service.create_planner_draft(
        "Hợp đồng CON-025 có chi phí tăng 15%.",
    )
    stored = planner_store.load_draft(created.draft_id)
    planner_store.update_draft(
        stored.output.model_copy(
            update={
                "status": "CONFIRMED",
                "requires_confirmation": False,
            }
        ),
        expected_version=stored.version,
        baseline=stored.baseline.model_copy(
            update={
                "execution_baseline_session_id": 82,
                "execution_baseline_hash": "test-baseline-hash",
            }
        ),
    )
    executions: list[PlannerScenarioExecutionResult] = []

    async def find_existing(*, draft_id, baseline_session_id):
        return executions[0] if executions else None

    async def execute(*, draft_id, baseline_session_id):
        await asyncio.sleep(0.01)
        result = _scenario_result(draft_id, baseline_session_id)
        executions.append(result)
        return result

    monkeypatch.setattr(
        planner_execution_service,
        "find_existing_planner_execution",
        find_existing,
    )
    monkeypatch.setattr(planner_service, "run_planner_execution", execute)

    first, second = await asyncio.gather(
        planner_service.execute_planner_draft(
            created.draft_id,
            baseline_session_id=82,
        ),
        planner_service.execute_planner_draft(
            created.draft_id,
            baseline_session_id=82,
        ),
    )

    assert first == second
    assert len(executions) == 1


@pytest.mark.asyncio
async def test_third_change_is_added_without_replacing_existing_changes(
    monkeypatch,
) -> None:
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)
    call_number = 0

    async def fake_run(_message, *, current_draft, session):
        nonlocal call_number
        call_number += 1
        if call_number == 1:
            return _ready_output(
                current_draft,
                [_change("finance_condition", "change-1")],
            )
        return _ready_output(
            current_draft,
            [
                _change("deadline", "change-1"),
                _change("finance_condition", "change-2"),
            ],
        )

    monkeypatch.setattr(planner_service, "run_planner_agent", fake_run)
    draft = await planner_service.create_planner_draft(
        "Hợp đồng CON-025 trễ 10 ngày và chi phí tăng 15%.",
    )
    expanded = await planner_service.process_planner_message(
        draft.draft_id,
        "Cần thêm 2 tỷ vốn.",
    )

    assert expanded.status == "READY_FOR_CONFIRMATION"
    assert expanded.missing_fields == []
    assert [change.category for change in expanded.changes] == [
        "deadline",
        "cost",
        "finance_condition",
    ]
    assert [(c.change_id, c.category) for c in expanded.changes] == [
        ("change-1", "deadline"),
        ("change-2", "cost"),
        ("change-3", "finance_condition"),
    ]


@pytest.mark.asyncio
async def test_draft_memory_is_isolated_and_reset_deletes_only_target(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        planner_service,
        "load_planner_baseline",
        lambda contract_id: _baseline(contract_id),
    )
    first_result = await planner_service.create_planner_draft(
        "Hợp đồng CON-025 có chi phí tăng 15%",
    )
    second_result = await planner_service.create_planner_draft(
        "Hợp đồng CON-026 trễ 10 ngày",
    )

    assert first_result.contract_id == "CON-025"
    assert second_result.contract_id == "CON-026"

    first_session = SupabasePlannerSession(first_result.draft_id, limit=12)
    second_session = SupabasePlannerSession(second_result.draft_id, limit=12)
    await first_session.add_items(
        [
            {"role": "user", "content": f"first-only-{index}"}
            for index in range(15)
        ]
    )
    first_items = await first_session.get_items()
    second_items = await second_session.get_items()
    assert len(first_items) == 12
    assert first_items[0]["content"] == "first-only-3"
    assert [item["role"] for item in second_items] == ["user", "assistant"]

    await planner_service.reset_planner_draft(first_result.draft_id)
    with pytest.raises(planner_service.PlannerDraftNotFoundError):
        await planner_service.get_planner_draft(first_result.draft_id)
    remaining = await planner_service.get_planner_draft(second_result.draft_id)
    assert remaining.contract_id == "CON-026"


@pytest.mark.asyncio
async def test_first_message_resolves_contract_semantically_without_fixed_pattern(
    monkeypatch,
) -> None:
    seen_candidates: list[PlannerContractCandidate] = []

    async def semantic_bootstrap(message, *, draft_id, contracts):
        seen_candidates.extend(contracts)
        return RoutedPlannerOutput(
            intent="CONTRACT",
            assistant_message="Đã nhận diện hợp đồng của Liên hiệp HTX Xanh.",
            contract_payload=PlannerContractPayload(
                contract_id="CON-004",
                contract_match_basis="CUSTOMER",
                contract_source_text="hợp tác xã xanh",
                contract_confidence=0.92,
                changes=[_change("cost")],
                missing_fields=[],
            ),
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", semantic_bootstrap)
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)

    result = await planner_service.create_planner_draft(
        "Hợp đồng triển khai mạng lưới hợp tác xã xanh tăng chi phí 15%."
    )

    assert result.contract_id == "CON-004"
    assert result.status == "READY_FOR_CONFIRMATION"
    assert {candidate.contract_id for candidate in seen_candidates} >= {
        "CON-004",
        "CON-025",
    }


@pytest.mark.asyncio
async def test_first_message_rejects_contract_outside_backend_catalog(
    monkeypatch,
) -> None:
    async def invalid_bootstrap(message, *, draft_id, contracts):
        return RoutedPlannerOutput(
            intent="CONTRACT",
            assistant_message="Đã nhận diện.",
            contract_payload=PlannerContractPayload(
                contract_id="CON-999",
                contract_match_basis="DESCRIPTION",
                contract_source_text="Hợp đồng lạ",
                contract_confidence=0.9,
                changes=[_change("cost")],
                missing_fields=[],
            ),
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", invalid_bootstrap)

    with pytest.raises(planner_service.PlannerContractNotFoundError, match="CON-999"):
        await planner_service.create_planner_draft("Hợp đồng lạ tăng chi phí.")


@pytest.mark.asyncio
async def test_first_message_rejects_ungrounded_low_confidence_selection(
    monkeypatch,
) -> None:
    async def uncertain_bootstrap(message, *, draft_id, contracts):
        return RoutedPlannerOutput(
            intent="CONTRACT",
            assistant_message="Có thể là CON-025.",
            contract_payload=PlannerContractPayload(
                contract_id="CON-025",
                contract_match_basis="DESCRIPTION",
                contract_source_text="Chi phí tăng",
                contract_confidence=0.4,
                changes=[_change("cost")],
                missing_fields=[],
            ),
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", uncertain_bootstrap)

    with pytest.raises(ValueError, match="chưa xác định chắc chắn"):
        await planner_service.create_planner_draft("Chi phí tăng 15%.")


@pytest.mark.asyncio
async def test_followup_cannot_switch_contract(monkeypatch) -> None:
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)

    async def fake_run(message, *, current_draft, session):
        return RoutedPlannerOutput(
            intent="CONTRACT",
            assistant_message="Chuyển hợp đồng.",
            contract_payload=PlannerContractPayload(
                contract_id="CON-026",
                contract_match_basis="CURRENT_DRAFT",
                contract_source_text=None,
                contract_confidence=1,
                changes=[_change("cost")],
                missing_fields=[],
            ),
        )

    monkeypatch.setattr(planner_service, "run_planner_agent", fake_run)
    draft = await planner_service.create_planner_draft(
        "Hợp đồng con-025 có chi phí tăng 15%."
    )

    with pytest.raises(planner_service.PlannerDraftConflictError, match="CON-026"):
        await planner_service.process_planner_message(
            draft.draft_id,
            "Chuyển sang hợp đồng CON-026.",
        )


def test_baseline_loader_is_read_only_and_contract_scoped(monkeypatch) -> None:
    statements: list[str] = []

    def fake_query(query: str, params: tuple | None = None):
        statements.append(str(query))
        if "FROM public.contract" in query:
            return [
                {
                    "contract_id": "CON-025",
                    "customer_id": "CUS-004",
                    "description": "Demo",
                    "start_date": "2026-01-01",
                    "end_date": "2026-12-31",
                    "status": "Active",
                    "contract_value": 10_000,
                    "gross_margin": 0.2,
                    "payment_terms": "30 ngày",
                }
            ]
        if "FROM public.orders" in query:
            assert params is not None
            assert params[0] == "CON-025"
            return [
                {
                    "order_id": "ORD-001",
                    "due_date": "2026-08-01",
                    "status": "Open",
                    "order_revenue": 5_000,
                    "estimated_cost": 4_000,
                }
            ]
        if "FROM public.invoice" in query:
            assert params is not None
            assert params[0] == "CON-025"
            return [
                {
                    "invoice_id": "INV-001",
                    "order_id": "ORD-001",
                    "due_date": "2026-08-15",
                    "status": "Unpaid",
                    "invoice_amount": 5_000,
                    "paid_date": None,
                }
            ]
        raise AssertionError(f"Unexpected SQL: {query}")

    monkeypatch.setattr(planner_service, "query_db", fake_query)
    monkeypatch.setattr(
        planner_service,
        "load_contract_credit_profiles",
        lambda contract_ids: {},
    )

    baseline = planner_service.load_planner_baseline("CON-025")

    assert baseline.contract_id == "CON-025"
    assert baseline.orders[0].order_id == "ORD-001"
    assert baseline.invoices[0].invoice_id == "INV-001"
    assert statements
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)


@pytest.mark.asyncio
async def test_planner_timeout_keeps_draft_unmodified(monkeypatch) -> None:
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)
    draft = await planner_service.create_planner_draft(
        "Hợp đồng CON-025 có chi phí tăng 15%."
    )

    async def slow_run(message, *, current_draft, session):
        import asyncio

        await asyncio.sleep(1)
        return _ready_output(current_draft, [_change("cost")])

    monkeypatch.setenv("PLANNER_TIMEOUT_SECONDS", "0.01")
    monkeypatch.setattr(planner_service, "run_planner_agent", slow_run)
    with pytest.raises(planner_service.PlannerAgentTimeoutError):
        await planner_service.process_planner_message(
            draft.draft_id,
            "Sửa chi phí thành tăng 20%.",
        )
    unchanged = await planner_service.get_planner_draft(draft.draft_id)
    assert unchanged == draft


def test_planner_api_lifecycle(monkeypatch) -> None:
    monkeypatch.delenv("PLANNER_ENABLED", raising=False)
    monkeypatch.setattr(planner_service, "load_planner_baseline", _baseline)

    async def fake_run(message, *, current_draft, session):
        return _ready_output(current_draft, [_change("cost")])

    monkeypatch.setattr(planner_service, "run_planner_agent", fake_run)

    async def validate(*_args, **_kwargs):
        return "test-baseline-hash"

    async def find_existing(**_kwargs):
        return None

    async def execute(*, draft_id, baseline_session_id):
        return _scenario_result(draft_id, baseline_session_id)

    monkeypatch.setattr(
        planner_execution_service,
        "validate_planner_draft_execution",
        validate,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "find_existing_planner_execution",
        find_existing,
    )
    monkeypatch.setattr(planner_service, "run_planner_execution", execute)

    created = client.post(
        "/planner/drafts",
        json={"message": "Hợp đồng CON-025 có chi phí tăng 15%."},
    )
    assert created.status_code == 201
    assert created.json()["status"] == "READY_FOR_CONFIRMATION"
    assert created.json()["contract_id"] == "CON-025"
    draft_id = created.json()["draft_id"]

    message = client.post(
        f"/planner/drafts/{draft_id}/messages",
        json={"message": "Chi phí tăng 15%."},
    )
    assert message.status_code == 200
    assert message.json()["status"] == "READY_FOR_CONFIRMATION"

    monkeypatch.delenv("PLANNER_BASELINE_SESSION_ID", raising=False)
    monkeypatch.setattr(
        planner_service,
        "resolve_planner_baseline_session_id",
        # Called with the draft's contract so the baseline can actually run it.
        lambda contract_id=None: 92,
    )
    confirmed = client.post(f"/planner/drafts/{draft_id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "COMPLETE"
    assert confirmed.json()["baseline_session_id"] == 92
    loaded = client.get(f"/planner/drafts/{draft_id}")
    assert loaded.status_code == 200
    assert loaded.json()["status"] == "CONFIRMED"

    reset = client.post(f"/planner/drafts/{draft_id}/reset")
    assert reset.status_code == 200
    assert reset.json() == {"draft_id": draft_id, "reset": True}
    assert client.get(f"/planner/drafts/{draft_id}").status_code == 404


def test_planner_chat_api_returns_general_without_draft(monkeypatch) -> None:
    async def general_run(message, *, draft_id, contracts):
        return RoutedPlannerOutput(
            intent="GENERAL",
            assistant_message="Xin chào! Hãy mô tả Crisis Card.",
            contract_payload=None,
        )

    monkeypatch.setattr(planner_service, "run_planner_bootstrap", general_run)

    response = client.post(
        "/planner/chat",
        json={"message": "hello", "draft_id": None},
    )

    assert response.status_code == 200
    assert response.json() == {
        "intent": "GENERAL",
        "assistant_message": "Xin chào! Hãy mô tả Crisis Card.",
        "draft": None,
    }
    assert "total;dur=" in response.headers["server-timing"]


def test_disabling_planner_does_not_affect_validated_run(monkeypatch) -> None:
    monkeypatch.setenv("PLANNER_ENABLED", "false")

    async def fake_existing_run(contract_id: str):
        return {
            "session_id": 901,
            "status": "running",
            "gated": True,
            "contract_id": contract_id,
        }

    monkeypatch.setattr(
        finance_completeness_service,
        "preflight_and_start_existing_contract",
        fake_existing_run,
    )

    disabled = client.post(
        "/planner/drafts",
        json={"message": "Hợp đồng CON-025 trễ 10 ngày."},
    )
    existing = client.post("/runs/validated", params={"contract_id": "CON-025"})

    assert disabled.status_code == 404
    assert existing.status_code == 200
    assert existing.json()["contract_id"] == "CON-025"
