from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

import pytest

from app.database.context_store import PipelineContextRecord
from app.schema.calculation_graph import ChangeOperation, CrisisField
from app.schema.crisis_scenario import (
    CrisisBatchScenarioCreateRequest,
    CrisisImpactRequest,
    CrisisScenarioCreateRequest,
)
from app.schema.crisis_scope import ScopeCrisisChange
from app.schema.decisionAgent import DecisionBatchOutput, DecisionCardOutput
from app.schema.finance_crisis import FinanceCrisisChange
from app.schema.handoff_packs import (
    FinanceBatchPack,
    FinanceFeaturePack,
    RiskBatchPack,
)
from app.service import crisis_scenario_service
from app.tools.writeLogs import build_finance_baseline_snapshot
from tests.test_calculation_graph_parser import _baseline_logs


def _cashflow(month: str, direct_cost: float, closing: float) -> dict:
    return {
        "month": month,
        "expected_cash_in": 500_000_000,
        "expected_cash_out": direct_cost + 200_000_000,
        "direct_cost": direct_cost,
        "opex": 100_000_000,
        "cash_reserve_minimum": 550_000_000,
        "projected_closing_cash": closing,
    }


def _context_record(
    *,
    payment_terms: str = "Possible LC/trade finance",
) -> PipelineContextRecord:
    finance, _, _ = _baseline_logs()
    finance["response"]["packs"][0]["finance_details"][
        "payment_terms"
    ] = payment_terms
    baseline = build_finance_baseline_snapshot({
        "source": "database",
        "scenario": None,
        "orders": [{
            "order_id": "ORD-007",
            "contract_id": "CON-005",
            "service_id": "SVC-001",
            "status": "In progress",
            "order_date": "2026-07-01",
            "due_date": "2026-09-15",
            "order_revenue": 800_000_000,
            "estimated_cost": 568_000_000,
        }],
        "contracts": [{
            "contract_id": "CON-005",
            "contract_value": 1_000_000_000,
            "start_date": "2026-06-01",
            "end_date": "2026-10-31",
            "status": "Active",
            "payment_terms": payment_terms,
        }],
        "invoices": [{
            "invoice_id": "INV-007",
            "order_id": "ORD-007",
            "issue_date": "2026-08-15",
            "due_date": "2026-09-15",
            "status": "Open",
            "invoice_amount": 150_000_000,
            "paid_date": None,
        }],
        "cashflow": [
            _cashflow("2026-06", 420_000_000, -160_000_000),
            _cashflow("2026-07", 200_000_000, 100_000_000),
            _cashflow("2026-08", 180_000_000, 180_000_000),
            _cashflow("2026-09", 150_000_000, 250_000_000),
            _cashflow("2026-10", 140_000_000, 300_000_000),
        ],
        "profile": {"target_gross_margin": 0.28},
    }, invoice_reference_date="2026-07-30")
    finance_response = finance["response"]
    finance_item = finance_response["packs"][0]
    finance_batch = FinanceBatchPack(
        contract_ids=["CON-005"],
        packs=[
            FinanceFeaturePack(
                case_id="CASE-CON-005",
                contract_id="CON-005",
                company_id="OPC-001",
                generated_at=datetime.now(UTC),
                contract_name=finance_item["contract_name"],
                source_record_ids=["CON-005", "ORD-007"],
                handoff_summary="Finance baseline for CON-005.",
                finance_details=finance_item["finance_details"],
            )
        ],
        portfolio_analysis=finance_response["portfolio_analysis"],
        baseline_inputs=baseline["baseline_inputs"],
        baseline_metadata=baseline["baseline_metadata"],
    )
    risk_batch = RiskBatchPack.model_validate({
        "contract_ids": ["CON-005"],
        "packs": [{
            "case_id": "CASE-CON-005",
            "contract_id": "CON-005",
            "generated_at": datetime.now(UTC),
            "overall_risk_level": None,
            "review_priority": "LOW",
            "rule_evaluations": [],
            "triggered_rule_ids": [],
            "handoff_summary": "No governed risk rule was triggered.",
        }],
    })
    decision_batch = DecisionBatchOutput(
        decisions=[
            DecisionCardOutput(
                contract_id="CON-005",
                accept_opportunity=False,
                recommended_option="APPROVE_WITH_CONDITION",
                protective_condition="Founder confirmation required.",
                capital_need=None,
                risk_level=None,
                review_priority="LOW",
                decision_status="review",
                reasons=[
                    "Finance baseline is available.",
                    "No governed risk rule was triggered.",
                    "Founder confirmation remains required.",
                ],
            )
        ]
    )
    return PipelineContextRecord(
        session_id=82,
        finance_pack=finance_batch,
        risk_pack=risk_batch,
        decision_pack=decision_batch,
    )


def _scenario_request(target_key: str) -> CrisisScenarioCreateRequest:
    return CrisisScenarioCreateRequest(
        scenario_id="CRISIS-001",
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        change=FinanceCrisisChange(
            change_id="CHG-001",
            target_key=target_key,
            operation=ChangeOperation.INCREASE_PERCENT,
            value=15,
            unit="PERCENT",
            source_text="Chi phí tăng 15%",
            parse_confidence=0.97,
        ),
    )


def _payment_scenario_request() -> CrisisScenarioCreateRequest:
    return CrisisScenarioCreateRequest(
        scenario_id="CRISIS-PAYMENT-001",
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        change=FinanceCrisisChange(
            change_id="CHG-PAYMENT",
            target_key="contract:CON-005:payment_terms",
            operation=ChangeOperation.REPLACE,
            value="Working capital 40%",
            unit="TEXT",
            crisis_field=CrisisField.PAYMENT,
            source_text="Điều khoản thanh toán thay đổi",
            parse_confidence=0.99,
        ),
    )


def _batch_scenario_request(
    *,
    allow_stacked_cost_effects: bool = True,
) -> CrisisBatchScenarioCreateRequest:
    return CrisisBatchScenarioCreateRequest(
        scenario_id="CRISIS-BATCH-001",
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        allow_stacked_cost_effects=allow_stacked_cost_effects,
        changes=[
            FinanceCrisisChange(
                change_id="CHG-ESTIMATED",
                target_key="order:ORD-007:estimated_cost",
                operation=ChangeOperation.ADD,
                value=6_000_000,
                unit="VND",
                source_text="Estimated cost tăng 6 triệu",
                parse_confidence=0.98,
            ),
            FinanceCrisisChange(
                change_id="CHG-DIRECT",
                target_key="cashflow:2026-07:direct_cost",
                operation=ChangeOperation.ADD,
                value=2_000_000,
                unit="VND",
                source_text="Direct cost tháng 7 tăng 2 triệu",
                parse_confidence=0.97,
            ),
        ],
    )


def test_scope_only_batch_reaches_all_downstream_context_without_fake_rows() -> None:
    context = _context_record()
    scenario = crisis_scenario_service.create_crisis_batch_scenario(
        CrisisBatchScenarioCreateRequest(
            scenario_id="CRISIS-SCOPE-001",
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            scope_changes=[ScopeCrisisChange(
                change_id="change-1::scope:number_of_provinces",
                planner_change_id="change-1",
                contract_id="CON-005",
                target_metric="number_of_provinces",
                operation=ChangeOperation.SET,
                before_value=20,
                after_value=24,
                unit="QUANTITY",
                source_text="Scope expands to 24 provinces",
                parse_confidence=1,
            )],
            input_source="MANUAL_FORM",
        ),
        context_record=context,
        persist=False,
    )

    assert scenario.input_source == "MANUAL_FORM"
    assert scenario.scope_outcomes[0].delta == 4
    assert scenario.finance_pack.baseline_inputs["scope_changes"][0][
        "after_value"
    ] == 24
    assert scenario.changes == []


def test_preview_reads_context_and_returns_dependencies_without_calculation() -> None:
    impact = crisis_scenario_service.preview_crisis_impact(
        CrisisImpactRequest(
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            target_key="cashflow:2026-06:direct_cost",
        ),
        context_record=_context_record(),
    )

    keys = {node["canonical_key"] for node in impact["impacted_nodes"]}
    assert "cashflow:2026-06:expected_cash_out" in keys
    assert "cashflow:2026-06:projected_closing_cash" in keys
    assert "cashflow:2026-06:reserve_gap" in keys
    assert "funding_need" in keys
    assert impact["required_calculators"] == ["liquidity_funding"]
    assert impact["baseline_metadata"]["source_snapshot_hash"].startswith(
        "sha256:"
    )


def test_estimated_cost_end_to_end_queries_graph_and_recalculates_finance() -> None:
    context = _context_record()
    original = deepcopy(context.model_dump(mode="json"))

    scenario = crisis_scenario_service.create_crisis_scenario(
        _scenario_request("order:ORD-007:estimated_cost"),
        context_record=context,
        persist=False,
    )

    impacted = {
        node["canonical_key"] for node in scenario.graph_impact["impacted_nodes"]
    }
    assert {
        "allocated_order_cost",
        "allocated_order_margin_amount",
        "allocated_order_margin_rate",
        "funding_need",
    }.issubset(impacted)
    assert scenario.graph_impact["required_calculators"] == [
        "liquidity_funding",
        "margin_analysis",
    ]
    assert scenario.finance_result.calculators_run == [
        "margin_analysis",
        "liquidity_funding",
    ]
    assert scenario.finance_result.before.target_value == 568_000_000
    assert scenario.finance_result.after.target_value == 653_200_000
    assert scenario.finance_result.deltas.target_value == 85_200_000
    assert scenario.execution.mode == "DETERMINISTIC_FINANCE_ENGINE"
    assert scenario.execution.finance_sdk_agent_called is False
    assert scenario.execution.graph_mode == "CONTEXT_IN_MEMORY"
    assert [step.stage for step in scenario.execution.steps] == [
        "LOAD_CONTEXT",
        "VERIFY_BASELINE",
        "BUILD_GRAPH",
        "QUERY_GRAPH_IMPACT",
        "RECALCULATE_FINANCE",
        "VERIFY_CALCULATOR_COVERAGE",
        "PERSIST_SCENARIO",
    ]
    assert scenario.execution.steps[-1].status == "SKIPPED"
    finance_stage = scenario.execution.steps[4]
    assert finance_stage.details["finance_sdk_agent_called"] is False
    assert finance_stage.details["calculators_run"] == [
        "margin_analysis",
        "liquidity_funding",
    ]
    assert context.model_dump(mode="json") == original


def test_payment_terms_end_to_end_queries_exact_contract_seed() -> None:
    context = _context_record()
    original = deepcopy(context.model_dump(mode="json"))

    scenario = crisis_scenario_service.create_crisis_scenario(
        _payment_scenario_request(),
        context_record=context,
        persist=False,
    )

    assert scenario.status == "COMPLETE"
    assert scenario.graph_impact["changed_node"]["canonical_key"] == (
        "contract:CON-005:payment_terms"
    )
    impacted = {
        node["canonical_key"]
        for node in scenario.graph_impact["impacted_nodes"]
    }
    assert "payment_terms" in impacted
    assert "decision" in impacted
    assert scenario.finance_result.requires_confirmation is False
    assert scenario.finance_result.payment_terms is not None
    assert (
        scenario.finance_result.payment_terms.cashflow_recalculated
        is False
    )
    assert scenario.finance_result.calculators_run == [
        "payment_terms_mapping",
        "liquidity_funding",
    ]
    assert (
        scenario.finance_result.scenario_inputs["contracts"][0][
            "payment_terms"
        ]
        == "Working capital 40%"
    )
    assert (
        scenario.finance_result.scenario_inputs["cashflow"]
        == context.finance_pack.baseline_inputs["cashflow"]
    )
    assert context.model_dump(mode="json") == original


def test_payment_terms_text_never_mutates_cashflow() -> None:
    scenario = crisis_scenario_service.create_crisis_scenario(
        _payment_scenario_request(),
        context_record=_context_record(
            payment_terms="Thanh toán chuyển khoản"
        ),
        persist=False,
    )

    assert scenario.status == "COMPLETE"
    assert scenario.finance_result.requires_confirmation is False
    assert (
        scenario.finance_result.before.liquidity_analysis
        == scenario.finance_result.after.liquidity_analysis
    )


def test_create_scenario_persists_envelope_once(monkeypatch) -> None:
    captured: dict = {}

    def fake_save(**kwargs):
        captured.update(kwargs)
        return {"scenario_id": kwargs["scenario_id"]}

    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        fake_save,
    )

    scenario = crisis_scenario_service.create_crisis_scenario(
        _scenario_request("cashflow:2026-06:direct_cost"),
        context_record=_context_record(),
    )

    assert scenario.scenario_id == "CRISIS-001"
    assert captured["scenario_id"] == "CRISIS-001"
    assert captured["baseline_session_id"] == 82
    assert captured["result_payload"].finance_result.after.target_value == (
        483_000_000
    )
    persistence = captured["result_payload"].execution.steps[-1]
    assert persistence.stage == "PERSIST_SCENARIO"
    assert persistence.status == "COMPLETE"


def test_batch_scenario_unions_graph_and_recalculates_once() -> None:
    context = _context_record()
    original = deepcopy(context.model_dump(mode="json"))

    scenario = crisis_scenario_service.create_crisis_batch_scenario(
        _batch_scenario_request(),
        context_record=context,
        persist=False,
    )

    assert scenario.scenario_kind == "BATCH"
    assert len(scenario.finance_result.changes) == 2
    assert scenario.finance_result.stacked_cost_effects_applied is True
    assert scenario.finance_result.calculators_run == [
        "margin_analysis",
        "liquidity_funding",
    ]
    assert scenario.graph_impact["required_calculators"] == [
        "liquidity_funding",
        "margin_analysis",
    ]
    assert FinanceBatchPack.model_validate(scenario.finance_pack)
    assert scenario.finance_pack.baseline_inputs["orders"][0][
        "estimated_cost"
    ] == 574_000_000
    assert scenario.finance_pack.baseline_metadata[
        "source_snapshot_hash"
    ] != context.finance_pack.baseline_metadata["source_snapshot_hash"]
    assert len(scenario.graph_impact["changed_nodes"]) == 2
    assert len(scenario.graph_impact["by_change"]) == 2
    impacted_ids = [
        node["node_id"]
        for node in scenario.graph_impact["impacted_nodes"]
    ]
    assert len(impacted_ids) == len(set(impacted_ids))

    cashflow = {
        row["month"]: row
        for row in scenario.finance_result.scenario_inputs["cashflow"]
    }
    assert cashflow["2026-07"]["direct_cost"] == 204_000_000
    assert [
        step.stage for step in scenario.execution.steps
    ].count("QUERY_GRAPH_IMPACT") == 2
    assert [
        step.stage for step in scenario.execution.steps
    ].count("MERGE_GRAPH_IMPACTS") == 1
    assert scenario.execution.steps[-1].stage == "PERSIST_SCENARIO"
    assert scenario.execution.steps[-1].status == "SKIPPED"
    assert context.model_dump(mode="json") == original


def test_batch_scenario_persists_once_and_failure_persists_nothing(
    monkeypatch,
) -> None:
    captured: list[dict] = []

    def fake_save(**kwargs):
        captured.append(kwargs)
        return {"scenario_id": kwargs["scenario_id"]}

    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        fake_save,
    )
    scenario = crisis_scenario_service.create_crisis_batch_scenario(
        _batch_scenario_request(),
        context_record=_context_record(),
    )

    assert scenario.scenario_id == "CRISIS-BATCH-001"
    assert len(captured) == 1
    assert captured[0]["request_payload"].scenario_kind == "BATCH"
    assert captured[0]["result_payload"].scenario_kind == "BATCH"
    assert FinanceBatchPack.model_validate(
        captured[0]["result_payload"].finance_pack
    )
    assert len(
        captured[0]["result_payload"].finance_result.changes
    ) == 2

    with pytest.raises(
        ValueError,
        match="allow_stacked_cost_effects=true",
    ):
        crisis_scenario_service.create_crisis_batch_scenario(
            _batch_scenario_request(
                allow_stacked_cost_effects=False,
            ),
            context_record=_context_record(),
        )
    assert len(captured) == 1


def test_missing_required_calculator_or_pack_failure_persists_nothing(
    monkeypatch,
) -> None:
    saved: list[dict] = []
    real_recalculate = (
        crisis_scenario_service.recalculate_finance_crisis_batch
    )

    def incomplete(*args, **kwargs):
        result = real_recalculate(*args, **kwargs)
        return result.model_copy(
            update={"calculators_run": ["liquidity_funding"]}
        )

    monkeypatch.setattr(
        crisis_scenario_service,
        "recalculate_finance_crisis_batch",
        incomplete,
    )
    monkeypatch.setattr(
        crisis_scenario_service,
        "save_crisis_scenario",
        lambda **kwargs: saved.append(kwargs),
    )
    with pytest.raises(RuntimeError, match="margin_analysis"):
        crisis_scenario_service.create_crisis_batch_scenario(
            _batch_scenario_request(),
            context_record=_context_record(),
        )
    assert saved == []

    monkeypatch.setattr(
        crisis_scenario_service,
        "recalculate_finance_crisis_batch",
        real_recalculate,
    )
    monkeypatch.setattr(
        crisis_scenario_service,
        "build_scenario_finance_pack",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            ValueError("invalid scenario FinanceBatchPack")
        ),
    )
    with pytest.raises(ValueError, match="invalid scenario FinanceBatchPack"):
        crisis_scenario_service.create_crisis_batch_scenario(
            _batch_scenario_request(),
            context_record=_context_record(),
        )
    assert saved == []


def test_scenario_rejects_modified_or_wrong_graph_baseline() -> None:
    context = _context_record()
    context.finance_pack.baseline_inputs["orders"][0]["estimated_cost"] = 1

    with pytest.raises(ValueError, match="hash mismatch"):
        crisis_scenario_service.create_crisis_scenario(
            _scenario_request("order:ORD-007:estimated_cost"),
            context_record=context,
            persist=False,
        )

    with pytest.raises(ValueError, match="does not belong"):
        crisis_scenario_service.create_crisis_scenario(
            {
                **_scenario_request(
                    "cashflow:2026-06:direct_cost"
                ).model_dump(mode="json"),
                "graph_id": "CALC-RUN-999",
            },
            context_record=_context_record(),
            persist=False,
        )


def test_production_path_loads_public_context_by_baseline_session(
    monkeypatch,
) -> None:
    context = _context_record()
    observed: list[int] = []

    def fake_load(session_id: int) -> PipelineContextRecord:
        observed.append(session_id)
        return context

    monkeypatch.setattr(
        crisis_scenario_service,
        "load_pipeline_context",
        fake_load,
    )

    impact = crisis_scenario_service.preview_crisis_impact(
        CrisisImpactRequest(
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            target_key="cashflow:2026-06:direct_cost",
        )
    )

    assert observed == [82]
    assert impact["changed_node"]["canonical_key"] == (
        "cashflow:2026-06:direct_cost"
    )


def test_context_session_must_match_requested_baseline() -> None:
    context_payload = _context_record().model_dump(mode="json")
    context_payload["session_id"] = 83

    with pytest.raises(ValueError, match="does not match"):
        crisis_scenario_service.preview_crisis_impact(
            CrisisImpactRequest(
                baseline_session_id=82,
                graph_id="CALC-RUN-82",
                target_key="cashflow:2026-06:direct_cost",
            ),
            context_payload=context_payload,
        )
