from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.database import planner_store
from app.schema.handoff_packs import FinanceBatchPack
from app.schema.plannerAgent import (
    CrisisChange,
    CrisisDraft,
    CrisisPlannerOutput,
    PlannerContractBaseline,
    PlannerOrderBaseline,
)
from app.service import (
    crisis_scenario_service,
    pipeline_service,
    planner_execution_service,
)
from app.Agent import validated_pipeline
from tests.test_crisis_scenario_service import _context_record


def _draft(
    *,
    category: str = "cost",
    target_record_ids: list[str] | None = None,
    payment_terms: str | float = "Working capital 40%",
) -> CrisisDraft:
    now = datetime.now(UTC)
    if category == "cost":
        change = CrisisChange(
            change_id="change-1",
            category="cost",
            operation="INCREASE_BY",
            value=15,
            unit="PERCENT",
            scope=(
                "SPECIFIC_ORDERS"
                if target_record_ids is not None
                else "REMAINING_ORDERS"
            ),
            target_record_ids=target_record_ids or [],
            source_text="Chi phí các đơn còn lại tăng 15%",
            confidence=0.99,
        )
    elif category == "cashflow_cost":
        change = CrisisChange(
            change_id="change-1",
            category="cost",
            operation="INCREASE_BY",
            value=5_000_000,
            unit="VND",
            scope="SPECIFIC_CASHFLOW_MONTHS",
            target_record_ids=["2026-07"],
            source_text="Chi phí trực tiếp tháng 2026-07 tăng 5 triệu",
            confidence=0.99,
        )
    elif category == "payment":
        change = CrisisChange(
            change_id="change-1",
            category="payment",
            operation="REPLACE_SCHEDULE",
            value=payment_terms,
            unit="SCHEDULE",
            scope="CONTRACT",
            source_text="Đổi điều khoản thanh toán thành working capital 40%",
            confidence=0.99,
        )
    elif category == "finance_condition":
        change = CrisisChange(
            change_id="change-1",
            category="finance_condition",
            operation="INCREASE_BY",
            value=5,
            unit="PERCENTAGE_POINTS",
            scope="BANK_PRODUCT",
            target_field="collateral_ratio",
            source_text="Collateral ratio tăng 5 điểm phần trăm",
            confidence=0.99,
        )
    elif category == "invoice_payment":
        change = CrisisChange(
            change_id="change-1",
            category="payment",
            operation="DELAY_BY",
            value=30,
            unit="DAYS",
            scope="UNPAID_INVOICES",
            source_text="Lùi invoice chưa trả 30 ngày",
            confidence=0.99,
        )
    else:
        change = CrisisChange(
            change_id="change-1",
            category="deadline",
            operation="DELAY_BY",
            value=10,
            unit="DAYS",
            scope="REMAINING_ORDERS",
            source_text="Lùi tiến độ 10 ngày",
            confidence=0.99,
        )
    return CrisisDraft(
        output=CrisisPlannerOutput(
            draft_id="draft-001",
            contract_id="CON-005",
            status="CONFIRMED",
            assistant_message="Confirmed",
            changes=[change],
        ),
        baseline=PlannerContractBaseline(
            contract_id="CON-005",
            end_date="2026-12-31",
            orders=[
                PlannerOrderBaseline(
                    order_id="ORD-007",
                    due_date="2026-09-15",
                    status="In progress",
                    estimated_cost=568_000_000,
                )
            ],
        ),
        version=4,
        created_at=now,
        updated_at=now,
    )


def _wire_context(
    monkeypatch,
    draft: CrisisDraft,
    *,
    baseline_payment_terms: str = "Possible LC/trade finance",
):
    context = _context_record(payment_terms=baseline_payment_terms)
    draft = draft.model_copy(
        update={
            "baseline": draft.baseline.model_copy(
                update={
                    "execution_baseline_session_id": 82,
                    "execution_baseline_hash": context.finance_pack.baseline_metadata[
                        "source_snapshot_hash"
                    ],
                },
                deep=True,
            )
        },
        deep=True,
    )
    monkeypatch.setattr(planner_store, "load_draft", lambda _draft_id: draft)
    monkeypatch.setattr(
        planner_execution_service,
        "load_pipeline_context",
        lambda _session_id: context,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "_load_existing",
        lambda _scenario_id: None,
    )
    staged: dict[str, object] = {}

    def stage(session_id, finance_pack):
        staged.update({
            "session_id": session_id,
            "finance_pack": finance_pack,
        })

    async def run_downstream(**_kwargs):
        staged["risk_pack"] = object()
        staged["decision_pack"] = object()
        return SimpleNamespace(
            status="COMPLETE",
            pending_approvals=[],
            validation_reports=[],
        )

    monkeypatch.setattr(planner_execution_service, "stage_pipeline_context", stage)
    monkeypatch.setattr(
        planner_execution_service,
        "activate_staged_pipeline_context",
        lambda _session_id: __import__("contextlib").nullcontext(),
    )
    monkeypatch.setattr(
        planner_execution_service,
        "get_staged_pipeline_context",
        lambda _session_id: SimpleNamespace(**staged),
    )
    monkeypatch.setattr(
        planner_execution_service,
        "commit_crisis_pipeline_context",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "discard_staged_pipeline_context",
        lambda _session_id: None,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "record_crisis_pipeline_failure",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "load_crisis_scenario_packs",
        lambda _baseline_session_id, _scenario_id: {
            "risk_pack": {"contract_ids": ["CON-005"]},
            "decision_pack": {"decisions": []},
        },
    )
    monkeypatch.setattr(
        validated_pipeline,
        "run_validated_downstream_pipeline",
        run_downstream,
    )
    return context


@pytest.mark.asyncio
async def test_execute_cost_builds_finance_pack_and_starts_downstream(
    monkeypatch,
) -> None:
    context = _wire_context(monkeypatch, _draft())
    original = deepcopy(context.model_dump(mode="json"))
    saved: list[dict] = []
    start_pipeline = AsyncMock(
        side_effect=AssertionError("full pipeline must not start")
    )
    monkeypatch.setattr(
        pipeline_service,
        "start_validated_pipeline_run",
        start_pipeline,
    )
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    assert result.status == "COMPLETE"
    assert result.scenario_session_id == 82
    assert result.graph_id == "CALC-RUN-82"
    assert result.calculators_run == [
        "margin_analysis",
        "liquidity_funding",
    ]
    assert len(saved) == 1
    envelope = saved[0]["result_payload"]
    scenario_pack = FinanceBatchPack.model_validate(envelope.finance_pack)
    assert scenario_pack.baseline_inputs["orders"][0][
        "estimated_cost"
    ] == 653_200_000
    assert (
        scenario_pack.baseline_metadata["baseline_hash"]
        == context.finance_pack.baseline_metadata["source_snapshot_hash"]
    )
    assert scenario_pack.baseline_metadata["scenario_id"] == result.scenario_id
    assert context.model_dump(mode="json") == original
    start_pipeline.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_payment_replaces_terms_in_valid_finance_pack(
    monkeypatch,
) -> None:
    _wire_context(monkeypatch, _draft(category="payment"))
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    scenario_pack = FinanceBatchPack.model_validate(
        saved[0]["result_payload"].finance_pack
    )
    assert result.status == "COMPLETE"
    assert result.calculators_run == [
        "payment_terms_mapping",
        "liquidity_funding",
    ]
    assert scenario_pack.baseline_inputs["contracts"][0][
        "payment_terms"
    ] == "Working capital 40%"
    assert scenario_pack.packs[0].finance_details[
        "payment_terms"
    ] == "Working capital 40%"


@pytest.mark.asyncio
async def test_execute_invoice_payment_delay_moves_cashflow_in_finance_pack(
    monkeypatch,
) -> None:
    _wire_context(monkeypatch, _draft(category="invoice_payment"))
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    scenario_pack = FinanceBatchPack.model_validate(
        saved[0]["result_payload"].finance_pack
    )
    assert result.status == "COMPLETE"
    assert result.calculators_run == ["liquidity_funding"]
    assert scenario_pack.baseline_inputs["invoices"][0]["due_date"] == (
        "2026-10-15"
    )
    cashflow = {
        row["month"]: row
        for row in scenario_pack.baseline_inputs["cashflow"]
    }
    assert cashflow["2026-09"]["expected_cash_in"] == 350_000_000
    assert cashflow["2026-10"]["expected_cash_in"] == 650_000_000
    assert cashflow["2026-09"]["projected_closing_cash"] == 100_000_000
    assert cashflow["2026-10"]["projected_closing_cash"] == 300_000_000
    request = saved[0]["request_payload"]
    assert request.changes[0].target_key == "invoice:INV-007:due_date"
    assert request.changes[0].operation.value == "SHIFT_DATE"
    assert request.changes[0].value == 30


@pytest.mark.asyncio
async def test_payment_fallback_does_not_invent_database_funding_amount(
    monkeypatch,
) -> None:
    context = _wire_context(
        monkeypatch,
        _draft(category="payment", payment_terms="Trade finance"),
    )
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    scenario_pack = FinanceBatchPack.model_validate(
        saved[0]["result_payload"].finance_pack
    )
    scenario_contract = scenario_pack.packs[0]
    assert context.finance_pack.baseline_metadata["source"] == "database"
    assert scenario_contract.requested_amount is None
    assert scenario_contract.finance_details["funding_need"][
        "requested_amount_source"
    ] == "missing"


@pytest.mark.asyncio
async def test_payment_terms_preserve_explicit_contract_funding_amount(
    monkeypatch,
) -> None:
    context = _wire_context(
        monkeypatch,
        _draft(
            category="payment",
            payment_terms="Performance bond 10%",
        ),
    )
    baseline_pack = context.finance_pack.packs[0]
    baseline_pack.requested_amount = 123_000_000
    baseline_pack.finance_details["funding_need"].update({
        "requested_amount_source": "contract",
        "requested_amount_status": "PROVIDED",
    })
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    scenario_pack = FinanceBatchPack.model_validate(
        saved[0]["result_payload"].finance_pack
    )
    scenario_contract = scenario_pack.packs[0]
    assert scenario_contract.requested_amount == 123_000_000
    assert scenario_contract.finance_details["funding_need"][
        "requested_amount_source"
    ] == "contract"
    assert scenario_contract.finance_details["funding_need"][
        "requested_amount_term"
    ] == "performance_bond"
    assert scenario_contract.finance_details["funding_need"][
        "requested_amount_percentage"
    ] == 10.0
    assert scenario_contract.finance_details["funding_need"][
        "performance_bond_percentage"
    ] == 10.0


@pytest.mark.asyncio
async def test_payment_terms_clear_stale_performance_bond_percentage(
    monkeypatch,
) -> None:
    context = _wire_context(
        monkeypatch,
        _draft(category="payment"),
        baseline_payment_terms="Performance bond 10%",
    )
    baseline_pack = context.finance_pack.packs[0]
    baseline_pack.requested_amount = 100_000_000
    funding = baseline_pack.finance_details["funding_need"]
    funding.update({
        "requested_amount_source": "payment_terms_percentage",
        "requested_amount_status": "CALCULATED",
        "requested_amount_percentage": 10.0,
        "requested_amount_term": "performance_bond",
        "performance_bond_percentage": 10.0,
    })
    baseline_pack.finance_details["contract_finance"] = {
        "funding_need": deepcopy(funding),
    }
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    scenario_pack = FinanceBatchPack.model_validate(
        saved[0]["result_payload"].finance_pack
    )
    details = scenario_pack.packs[0].finance_details
    assert details["funding_need"]["performance_bond_percentage"] is None
    assert details["contract_finance"]["funding_need"][
        "performance_bond_percentage"
    ] is None


@pytest.mark.asyncio
async def test_payment_terms_set_performance_bond_percentage(
    monkeypatch,
) -> None:
    _wire_context(
        monkeypatch,
        _draft(
            category="payment",
            payment_terms="Performance bond 10%",
        ),
    )
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    scenario_pack = FinanceBatchPack.model_validate(
        saved[0]["result_payload"].finance_pack
    )
    funding = scenario_pack.packs[0].finance_details["funding_need"]
    assert funding["performance_bond_percentage"] == 10.0
    assert funding["requested_amount_term"] == "performance_bond"


@pytest.mark.asyncio
async def test_cost_change_refreshes_finance_status_and_summary(
    monkeypatch,
) -> None:
    context = _wire_context(monkeypatch, _draft())
    details = context.finance_pack.packs[0].finance_details
    execution = {
        "finance_status": "ON_TRACK",
        "missing_metrics": [],
        "invoice_totals": {},
    }
    details["finance_status"] = "ON_TRACK"
    details["execution_finance"] = deepcopy(execution)
    details["contract_finance"] = {
        "execution_finance": deepcopy(execution),
        "invoice_metrics": {},
        "funding_need": deepcopy(details["funding_need"]),
    }
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    scenario_pack = FinanceBatchPack.model_validate(
        saved[0]["result_payload"].finance_pack
    )
    scenario_contract = scenario_pack.packs[0]
    scenario_details = scenario_contract.finance_details
    assert scenario_details["contract_margin"]["below_target"] is True
    assert scenario_details["finance_status"] == "ACTION_REQUIRED"
    assert scenario_details["execution_finance"]["finance_status"] == (
        "ACTION_REQUIRED"
    )
    assert scenario_details["contract_finance"]["execution_finance"][
        "finance_status"
    ] == "ACTION_REQUIRED"
    assert result.scenario_id in scenario_contract.handoff_summary
    assert "ACTION_REQUIRED" in scenario_contract.handoff_summary


@pytest.mark.asyncio
async def test_execute_cashflow_cost_uses_direct_cost_graph_target(
    monkeypatch,
) -> None:
    _wire_context(monkeypatch, _draft(category="cashflow_cost"))
    saved: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs) or kwargs,
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    request = saved[0]["request_payload"]
    scenario_pack = saved[0]["result_payload"].finance_pack
    july = next(
        row
        for row in scenario_pack.baseline_inputs["cashflow"]
        if row["month"] == "2026-07"
    )
    assert result.calculators_run == ["liquidity_funding"]
    assert july["direct_cost"] == 205_000_000
    assert request.changes[0].target_key == (
        "cashflow:2026-07:direct_cost"
    )
    assert request.changes[0].planner_change_id == "change-1"


@pytest.mark.asyncio
async def test_execute_retry_returns_existing_without_recalculation(
    monkeypatch,
) -> None:
    context = _wire_context(monkeypatch, _draft())
    captured: dict = {}

    def save(**kwargs):
        captured.update(kwargs)
        return kwargs

    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        save,
    )
    first = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )
    entry = {
        "scenario_id": first.scenario_id,
        "baseline_session_id": 82,
        "graph_id": first.graph_id,
        "status": "COMPLETE",
        "request_payload": captured["request_payload"].model_dump(mode="json"),
        "result_payload": captured["result_payload"].model_dump(mode="json"),
        "downstream": {
            "session_id": first.scenario_session_id,
            "status": "COMPLETE",
        },
    }
    monkeypatch.setattr(
        planner_execution_service,
        "_load_existing",
        lambda _scenario_id: entry,
    )
    monkeypatch.setattr(
        crisis_scenario_service,
        "create_crisis_batch_scenario",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("retry must not recalculate")
        ),
    )

    second = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    assert second == first
    assert context.finance_pack.baseline_inputs["orders"][0][
        "estimated_cost"
    ] == 568_000_000


@pytest.mark.asyncio
async def test_scenario_writes_back_to_the_baseline_session(monkeypatch) -> None:
    """A crisis reuses its baseline session instead of allocating a new one."""

    _wire_context(monkeypatch, _draft())
    committed: list[dict] = []
    staged_sessions: list[int] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: kwargs,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "commit_crisis_pipeline_context",
        lambda **kwargs: committed.append(kwargs),
    )
    original_stage = planner_execution_service.stage_pipeline_context
    monkeypatch.setattr(
        planner_execution_service,
        "stage_pipeline_context",
        lambda session_id, finance_pack: (
            staged_sessions.append(session_id),
            original_stage(session_id, finance_pack),
        )[1],
    )

    result = await planner_execution_service.execute_confirmed_planner_draft(
        draft_id="draft-001",
        baseline_session_id=82,
    )

    assert staged_sessions == [82]
    assert result.scenario_session_id == 82
    assert committed[0]["baseline_session_id"] == 82
    assert "scenario_session_id" not in committed[0]
    assert {"finance_pack", "risk_pack", "decision_pack"} <= set(committed[0])


@pytest.mark.asyncio
async def test_downstream_failure_does_not_commit_partial_context(
    monkeypatch,
) -> None:
    _wire_context(monkeypatch, _draft())
    committed: list[dict] = []
    failures: list[dict] = []
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: kwargs,
    )

    async def fail_downstream(**_kwargs):
        raise RuntimeError("Risk stage failed")

    monkeypatch.setattr(
        validated_pipeline,
        "run_validated_downstream_pipeline",
        fail_downstream,
    )
    monkeypatch.setattr(
        planner_execution_service,
        "commit_crisis_pipeline_context",
        lambda **kwargs: committed.append(kwargs),
    )
    monkeypatch.setattr(
        planner_execution_service,
        "record_crisis_pipeline_failure",
        lambda **kwargs: failures.append(kwargs),
    )

    with pytest.raises(RuntimeError, match="Risk stage failed"):
        await planner_execution_service.execute_confirmed_planner_draft(
            draft_id="draft-001",
            baseline_session_id=82,
        )

    assert committed == []
    assert failures[0]["baseline_session_id"] == 82
    assert "Risk stage failed" in failures[0]["error_message"]


@pytest.mark.asyncio
async def test_confirmed_draft_cannot_switch_baseline_session(
    monkeypatch,
) -> None:
    _wire_context(monkeypatch, _draft())
    create = AsyncMock()
    monkeypatch.setattr(
        crisis_scenario_service,
        "create_crisis_batch_scenario",
        create,
    )

    with pytest.raises(
        planner_execution_service.PlannerDraftConflictError,
        match="bound to another baseline_session_id",
    ):
        await planner_execution_service.execute_confirmed_planner_draft(
            draft_id="draft-001",
            baseline_session_id=83,
        )

    create.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("draft", "message"),
    [
        (
            _draft(category="payment", payment_terms=40.0),
            "must be text",
        ),
        (
            _draft(target_record_ids=["ORD-999"]),
            "does not belong",
        ),
    ],
)
async def test_unsupported_or_foreign_change_fails_before_persistence(
    monkeypatch,
    draft,
    message,
) -> None:
    _wire_context(monkeypatch, draft)
    save = AsyncMock()
    monkeypatch.setattr(
        crisis_scenario_service,
        "create_crisis_batch_scenario",
        save,
    )

    with pytest.raises(ValueError, match=message):
        await planner_execution_service.execute_confirmed_planner_draft(
            draft_id="draft-001",
            baseline_session_id=82,
        )
    save.assert_not_awaited()
