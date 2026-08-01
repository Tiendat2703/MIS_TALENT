from __future__ import annotations

from copy import deepcopy
from datetime import date

import pytest
from pydantic import ValidationError

from app.schema.calculation_graph import ChangeOperation, CrisisField
from app.schema.finance_crisis import (
    FinanceCrisisBatchRequest,
    FinanceCrisisChange,
    FinanceCrisisRequest,
)
from app.service.finance_crisis_service import (
    apply_change_value,
    recalculate_finance_crisis_batch,
    run_finance_crisis,
)


def _baseline_inputs() -> dict:
    return {
        "orders": [
            {
                "order_id": "ORD-007",
                "contract_id": "CON-005",
                "service_id": "SVC-001",
                "status": "In progress",
                "order_date": "2026-07-01",
                "due_date": "2026-09-15",
                "order_revenue": 800_000_000,
                "estimated_cost": 568_000_000,
            }
        ],
        "contracts": [{
            "contract_id": "CON-005",
            "contract_value": 1_000_000_000,
            "start_date": "2026-06-01",
            "end_date": "2026-10-31",
            "payment_terms": "Possible LC/trade finance",
        }],
        "services": [{"service_id": "SVC-001"}],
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
            {
                "month": "2026-06",
                "expected_cash_in": 428_000_000,
                "expected_cash_out": 610_000_000,
                "direct_cost": 420_000_000,
                "opex": 122_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": -160_000_000,
            },
            {
                "month": "2026-07",
                "expected_cash_in": 700_000_000,
                "expected_cash_out": 400_000_000,
                "direct_cost": 200_000_000,
                "opex": 100_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 100_000_000,
            },
            {
                "month": "2026-08",
                "expected_cash_in": 600_000_000,
                "expected_cash_out": 350_000_000,
                "direct_cost": 180_000_000,
                "opex": 100_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 180_000_000,
            },
            {
                "month": "2026-09",
                "expected_cash_in": 500_000_000,
                "expected_cash_out": 300_000_000,
                "direct_cost": 150_000_000,
                "opex": 90_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 250_000_000,
            },
            {
                "month": "2026-10",
                "expected_cash_in": 450_000_000,
                "expected_cash_out": 280_000_000,
                "direct_cost": 140_000_000,
                "opex": 80_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 300_000_000,
            },
        ],
        "profile": {"target_gross_margin": 0.28},
    }


def _request(
    target_key: str,
    operation: ChangeOperation = ChangeOperation.INCREASE_PERCENT,
    value: str | int | float = 15,
    unit: str | None = "PERCENT",
    crisis_field: CrisisField = CrisisField.COST,
) -> FinanceCrisisRequest:
    return FinanceCrisisRequest(
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        change=FinanceCrisisChange(
            change_id="CHG-001",
            target_key=target_key,
            operation=operation,
            value=value,
            unit=unit,
            crisis_field=crisis_field,
            source_text="Chi phí tăng 15%",
            parse_confidence=0.97,
        ),
    )


def _batch_changes(
    *,
    direct_operation: ChangeOperation = ChangeOperation.ADD,
    direct_value: int | float = 2_000_000,
    reverse: bool = False,
) -> list[FinanceCrisisChange]:
    direct_unit = (
        "PERCENT"
        if direct_operation
        in {
            ChangeOperation.INCREASE_PERCENT,
            ChangeOperation.DECREASE_PERCENT,
        }
        else "VND"
    )
    changes = [
        FinanceCrisisChange(
            change_id="CHG-ESTIMATED",
            target_key="order:ORD-007:estimated_cost",
            operation=ChangeOperation.ADD,
            value=6_000_000,
            unit="VND",
            source_text="Chi phí dự kiến của ORD-007 tăng 6 triệu",
            parse_confidence=0.98,
        ),
        FinanceCrisisChange(
            change_id="CHG-DIRECT",
            target_key="cashflow:2026-07:direct_cost",
            operation=direct_operation,
            value=direct_value,
            unit=direct_unit,
            source_text="Direct cost tháng 2026-07 thay đổi",
            parse_confidence=0.97,
        ),
    ]
    return list(reversed(changes)) if reverse else changes


def _payment_change(
    value: str = "Working capital 40%",
    *,
    change_id: str = "CHG-PAYMENT",
) -> FinanceCrisisChange:
    return FinanceCrisisChange(
        change_id=change_id,
        target_key="contract:CON-005:payment_terms",
        operation=ChangeOperation.REPLACE,
        value=value,
        unit="TEXT",
        crisis_field=CrisisField.PAYMENT,
        source_text="Điều khoản thanh toán thay đổi",
        parse_confidence=0.99,
    )


def _invoice_due_date_change() -> FinanceCrisisChange:
    return FinanceCrisisChange(
        change_id="CHG-INVOICE-DUE",
        target_key="invoice:INV-007:due_date",
        operation=ChangeOperation.SHIFT_DATE,
        value=30,
        unit="DAYS",
        crisis_field=CrisisField.PAYMENT,
        source_text="Invoice INV-007 thanh toán chậm 30 ngày",
        parse_confidence=0.99,
    )


def test_estimated_cost_scenario_recalculates_margin_and_liquidity_immutably() -> None:
    baseline = _baseline_inputs()
    original = deepcopy(baseline)

    result = run_finance_crisis(
        _request("order:ORD-007:estimated_cost"),
        baseline_inputs=baseline,
    )

    assert baseline == original
    assert result.before.target_value == 568_000_000
    assert result.after.target_value == 653_200_000
    assert result.deltas.target_value == 85_200_000
    assert result.calculators_run == [
        "margin_analysis",
        "liquidity_funding",
    ]
    assert result.execution_mode == "DETERMINISTIC_FINANCE_ENGINE"
    assert result.finance_sdk_agent_called is False
    assert [step.stage for step in result.calculation_trace] == [
        "RESOLVE_TARGET",
        "RUN_MARGIN_BASELINE",
        "APPLY_CHANGE",
        "RUN_MARGIN_SCENARIO",
        "ALLOCATE_ORDER_COST",
        "PROPAGATE_CASHFLOW",
        "RUN_LIQUIDITY_BASELINE",
        "RUN_LIQUIDITY_SCENARIO",
    ]

    before_margin = result.before.margin_analysis
    after_margin = result.after.margin_analysis
    assert before_margin is not None
    assert after_margin is not None
    assert before_margin["portfolio_cost"] == 568_000_000
    assert before_margin["portfolio_margin_amount"] == 232_000_000
    assert before_margin["portfolio_margin_pct"] == 0.29
    assert after_margin["portfolio_cost"] == 653_200_000
    assert after_margin["portfolio_margin_amount"] == 146_800_000
    assert after_margin["portfolio_margin_pct"] == 0.1835
    assert result.deltas.margin_analysis == {
        "portfolio_cost": 85_200_000,
        "portfolio_margin_amount": -85_200_000,
        "portfolio_margin_pct": -0.1065,
        "order_margin_amount": -85_200_000,
        "order_margin_pct": -0.1065,
    }

    assert result.allocation is not None
    assert result.allocation.policy == "EVEN_BETWEEN_ORDER_AND_DUE_MONTH"
    assert [
        (month.month, month.delta)
        for month in result.allocation.months
    ] == [
        ("2026-07", 28_400_000),
        ("2026-08", 28_400_000),
        ("2026-09", 28_400_000),
    ]
    assert result.allocation.in_horizon_delta == 85_200_000
    assert result.allocation.out_of_horizon_delta == 0

    scenario_cashflow = {
        row["month"]: row for row in result.scenario_inputs["cashflow"]
    }
    assert scenario_cashflow["2026-07"]["direct_cost"] == 228_400_000
    assert scenario_cashflow["2026-07"]["expected_cash_out"] == 428_400_000
    assert (
        scenario_cashflow["2026-07"]["projected_closing_cash"]
        == 71_600_000
    )
    assert (
        scenario_cashflow["2026-08"]["projected_closing_cash"]
        == 123_200_000
    )
    assert (
        scenario_cashflow["2026-09"]["projected_closing_cash"]
        == 164_800_000
    )
    assert (
        scenario_cashflow["2026-10"]["projected_closing_cash"]
        == 214_800_000
    )


def test_direct_cost_scenario_overlays_target_month_and_future_closing_cash() -> None:
    result = run_finance_crisis(
        _request("cashflow:2026-06:direct_cost"),
        baseline_inputs=_baseline_inputs(),
    )

    assert result.before.target_value == 420_000_000
    assert result.after.target_value == 483_000_000
    assert result.deltas.target_value == 63_000_000
    assert result.allocation is None
    assert result.calculators_run == ["liquidity_funding"]
    assert result.finance_sdk_agent_called is False
    assert [step.stage for step in result.calculation_trace] == [
        "RESOLVE_TARGET",
        "APPLY_CHANGE",
        "PROPAGATE_CASHFLOW",
        "RUN_LIQUIDITY_BASELINE",
        "RUN_LIQUIDITY_SCENARIO",
    ]
    apply_step = result.calculation_trace[1]
    assert apply_step.component.endswith("apply_change_value")
    assert apply_step.inputs["before_value"] == 420_000_000
    assert apply_step.outputs == {
        "after_value": 483_000_000,
        "delta": 63_000_000,
    }
    propagation = result.calculation_trace[2]
    affected = propagation.outputs["affected_months"]
    assert affected[0]["month"] == "2026-06"
    assert affected[0]["direct_cost_after"] == 483_000_000
    assert affected[-1]["projected_closing_cash_after"] == 237_000_000
    assert result.calculation_trace[3].outputs["funding_need"] == 710_000_000
    assert result.calculation_trace[4].outputs["funding_need"] == 773_000_000
    assert result.before.margin_analysis is None
    assert result.after.margin_analysis is None

    rows = {
        row["month"]: row for row in result.scenario_inputs["cashflow"]
    }
    assert rows["2026-06"]["direct_cost"] == 483_000_000
    assert rows["2026-06"]["expected_cash_out"] == 673_000_000
    assert rows["2026-06"]["projected_closing_cash"] == -223_000_000
    assert rows["2026-07"]["direct_cost"] == 200_000_000
    assert rows["2026-07"]["projected_closing_cash"] == 37_000_000
    assert rows["2026-10"]["projected_closing_cash"] == 237_000_000
    assert result.after.liquidity_analysis["funding_need"] == 773_000_000
    assert result.deltas.funding_need == 63_000_000


def test_payment_terms_scenario_maps_financing_without_mutating_cashflow() -> None:
    baseline = _baseline_inputs()
    original = deepcopy(baseline)
    request = FinanceCrisisRequest(
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        change=_payment_change(),
    )

    result = run_finance_crisis(request, baseline_inputs=baseline)

    assert baseline == original
    assert result.before.target_value == "Possible LC/trade finance"
    assert result.after.target_value == "Working capital 40%"
    assert result.deltas.target_value is None
    assert result.deltas.target_changed is True
    assert result.requires_confirmation is False
    assert result.calculators_run == [
        "payment_terms_mapping",
        "liquidity_funding",
    ]
    assert result.payment_terms is not None
    assert result.payment_terms.cashflow_recalculated is False
    assert result.payment_terms.requires_confirmation is False
    assert result.payment_terms.cashflow_effect == (
        "NONE_PAYMENT_TERMS_ONLY"
    )
    assert result.payment_terms.funding_term_before == {
        "amount": 1_000_000_000,
        "source": "payment_terms_full_contract_fallback",
        "status": "ESTIMATED",
        "formula": "contract_value × 100%",
        "percentage": 100.0,
        "term": "trade_finance",
    }
    assert result.payment_terms.funding_term_after == {
        "amount": 400_000_000,
        "source": "payment_terms_percentage",
        "status": "CALCULATED",
        "formula": "contract_value × 40%",
        "percentage": 40.0,
        "term": "working_capital",
    }

    scenario_contract = result.scenario_inputs["contracts"][0]
    assert scenario_contract["payment_terms"] == "Working capital 40%"
    assert result.scenario_inputs["cashflow"] == original["cashflow"]
    assert result.before.liquidity_analysis["funding_need"] == 710_000_000
    assert result.after.liquidity_analysis["funding_need"] == 710_000_000
    assert result.deltas.funding_need == 0
    assert [step.stage for step in result.calculation_trace] == [
        "RESOLVE_TARGET",
        "APPLY_CHANGE",
        "MAP_PAYMENT_TERMS",
        "RUN_LIQUIDITY_BASELINE",
        "RUN_LIQUIDITY_SCENARIO",
    ]


def test_payment_terms_without_contract_value_still_never_invents_cashflow() -> None:
    baseline = _baseline_inputs()
    baseline["contracts"][0]["contract_value"] = None
    original_cashflow = deepcopy(baseline["cashflow"])
    request = FinanceCrisisRequest(
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        change=_payment_change(),
    )

    result = run_finance_crisis(request, baseline_inputs=baseline)

    assert result.requires_confirmation is False
    assert result.payment_terms is not None
    assert result.payment_terms.cashflow_recalculated is False
    assert result.payment_terms.requires_confirmation is False
    assert result.payment_terms.funding_term_before is None
    assert result.payment_terms.funding_term_after is None
    assert result.scenario_inputs["cashflow"] == original_cashflow
    assert (
        result.scenario_inputs["contracts"][0]["payment_terms"]
        == "Working capital 40%"
    )


def test_invoice_due_date_delay_moves_expected_cash_in_and_recalculates_liquidity() -> None:
    baseline = _baseline_inputs()
    original = deepcopy(baseline)

    result = run_finance_crisis(
        FinanceCrisisRequest(
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            change=_invoice_due_date_change(),
        ),
        baseline_inputs=baseline,
    )

    assert baseline == original
    assert result.before.target_value == "2026-09-15"
    assert result.after.target_value == "2026-10-15"
    assert result.deltas.target_value is None
    assert result.calculators_run == ["liquidity_funding"]
    assert result.invoice_due_date is not None
    assert result.invoice_due_date.cashflow_effect == "MOVE_EXPECTED_CASH_IN"
    assert result.scenario_inputs["invoices"][0]["due_date"] == "2026-10-15"
    cashflow = {
        row["month"]: row for row in result.scenario_inputs["cashflow"]
    }
    assert cashflow["2026-09"]["expected_cash_in"] == 350_000_000
    assert cashflow["2026-10"]["expected_cash_in"] == 600_000_000
    assert cashflow["2026-09"]["projected_closing_cash"] == 100_000_000
    assert cashflow["2026-10"]["projected_closing_cash"] == 300_000_000
    assert [step.stage for step in result.calculation_trace] == [
        "RESOLVE_TARGET",
        "APPLY_CHANGE",
        "PROPAGATE_INVOICE_CASHFLOW",
        "RUN_LIQUIDITY_BASELINE",
        "RUN_LIQUIDITY_SCENARIO",
    ]


def test_batch_stacks_estimated_and_direct_cost_atomically() -> None:
    baseline = _baseline_inputs()
    original = deepcopy(baseline)
    request = FinanceCrisisBatchRequest(
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        changes=_batch_changes(),
        allow_stacked_cost_effects=True,
    )

    result = recalculate_finance_crisis_batch(
        request,
        baseline_inputs=baseline,
    )

    assert baseline == original
    assert result.stacked_cost_effects_applied is True
    assert result.calculators_run == [
        "margin_analysis",
        "liquidity_funding",
    ]

    estimated, direct = result.changes
    assert estimated.baseline_before == 568_000_000
    assert estimated.change_after == 574_000_000
    assert estimated.change_delta == 6_000_000
    assert estimated.scenario_after == 574_000_000
    assert estimated.allocation is not None
    assert [
        (month.month, month.delta)
        for month in estimated.allocation.months
    ] == [
        ("2026-07", 2_000_000),
        ("2026-08", 2_000_000),
        ("2026-09", 2_000_000),
    ]

    assert direct.baseline_before == 200_000_000
    assert direct.change_after == 202_000_000
    assert direct.change_delta == 2_000_000
    # Includes both the explicit +2m and ORD-007's allocated +2m.
    assert direct.scenario_after == 204_000_000

    scenario_orders = result.scenario_inputs["orders"]
    assert scenario_orders[0]["estimated_cost"] == 574_000_000
    scenario_cashflow = {
        row["month"]: row for row in result.scenario_inputs["cashflow"]
    }
    assert scenario_cashflow["2026-07"]["direct_cost"] == 204_000_000
    assert scenario_cashflow["2026-08"]["direct_cost"] == 182_000_000
    assert scenario_cashflow["2026-09"]["direct_cost"] == 152_000_000

    assert result.before.margin_analysis is not None
    assert result.after.margin_analysis is not None
    assert result.before.margin_analysis["portfolio_cost"] == 568_000_000
    assert result.after.margin_analysis["portfolio_cost"] == 574_000_000
    assert result.after.margin_analysis["portfolio_margin_amount"] == 226_000_000
    assert result.after.margin_analysis["portfolio_margin_pct"] == 0.2825
    assert result.deltas.margin_analysis == {
        "portfolio_cost": 6_000_000,
        "portfolio_margin_amount": -6_000_000,
        "portfolio_margin_pct": -0.0075,
        "order:ORD-007:margin_amount": -6_000_000,
        "order:ORD-007:margin_pct": -0.0075,
    }
    assert result.before.liquidity_analysis["funding_need"] == 710_000_000
    assert result.after.liquidity_analysis["funding_need"] == 710_000_000
    assert result.deltas.funding_need == 0

    stages = [step.stage for step in result.calculation_trace]
    assert stages.count("AGGREGATE_COST_DELTAS") == 1
    assert stages.count("PROPAGATE_CASHFLOW") == 1
    assert stages.count("RUN_MARGIN_BASELINE") == 1
    assert stages.count("RUN_MARGIN_SCENARIO") == 1
    assert stages.count("RUN_LIQUIDITY_BASELINE") == 1
    assert stages.count("RUN_LIQUIDITY_SCENARIO") == 1


def test_batch_combines_cost_and_payment_terms_from_one_baseline() -> None:
    baseline = _baseline_inputs()
    changes = [
        FinanceCrisisChange(
            change_id="CHG-DIRECT",
            target_key="cashflow:2026-07:direct_cost",
            operation=ChangeOperation.ADD,
            value=2_000_000,
            unit="VND",
            source_text="Direct cost tăng 2 triệu",
            parse_confidence=0.99,
        ),
        _payment_change(),
    ]

    result = recalculate_finance_crisis_batch(
        FinanceCrisisBatchRequest(
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            changes=changes,
        ),
        baseline_inputs=baseline,
    )

    assert result.requires_confirmation is False
    assert result.calculators_run == [
        "payment_terms_mapping",
        "liquidity_funding",
    ]
    direct, payment = result.changes
    assert direct.target_kind == "CASHFLOW_DIRECT_COST"
    assert direct.change_delta == 2_000_000
    assert direct.scenario_after == 202_000_000
    assert payment.target_kind == "CONTRACT_PAYMENT_TERMS"
    assert payment.change_delta is None
    assert payment.payment_terms is not None
    assert payment.payment_terms.cashflow_recalculated is False
    assert payment.scenario_after == "Working capital 40%"

    cashflow = {
        row["month"]: row for row in result.scenario_inputs["cashflow"]
    }
    assert cashflow["2026-06"]["projected_closing_cash"] == -160_000_000
    assert cashflow["2026-07"]["projected_closing_cash"] == 98_000_000
    assert cashflow["2026-08"]["projected_closing_cash"] == 178_000_000
    assert result.deltas.cashflow
    stages = [step.stage for step in result.calculation_trace]
    assert stages.count("AGGREGATE_COST_DELTAS") == 1
    assert stages.count("PROPAGATE_CASHFLOW") == 1
    assert stages.count("MAP_PAYMENT_TERMS") == 1
    assert stages.count("RUN_LIQUIDITY_BASELINE") == 1
    assert stages.count("RUN_LIQUIDITY_SCENARIO") == 1


def test_batch_invoice_due_date_moves_receipt_and_preserves_margin() -> None:
    baseline = _baseline_inputs()
    result = recalculate_finance_crisis_batch(
        FinanceCrisisBatchRequest(
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            changes=[_invoice_due_date_change()],
        ),
        baseline_inputs=baseline,
    )

    assert result.calculators_run == ["liquidity_funding"]
    assert result.before.margin_analysis is None
    assert result.after.margin_analysis is None
    applied = result.changes[0]
    assert applied.target_kind == "INVOICE_DUE_DATE"
    assert applied.baseline_before == "2026-09-15"
    assert applied.change_after == "2026-10-15"
    assert applied.change_delta is None
    assert applied.scenario_after == "2026-10-15"
    assert applied.invoice_due_date is not None
    cashflow = {
        row["month"]: row for row in result.scenario_inputs["cashflow"]
    }
    assert cashflow["2026-09"]["expected_cash_in"] == 350_000_000
    assert cashflow["2026-10"]["expected_cash_in"] == 600_000_000
    assert result.deltas.cashflow == []
    assert result.deltas.cashflow_income
    assert "MAP_INVOICE_DUE_DATE" in [
        step.stage for step in result.calculation_trace
    ]
    assert "PROPAGATE_INVOICE_CASHFLOW" in [
        step.stage for step in result.calculation_trace
    ]


def test_batch_rejects_overlapping_cost_effects_without_opt_in() -> None:
    request = FinanceCrisisBatchRequest(
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        changes=_batch_changes(),
    )

    with pytest.raises(ValueError, match="allow_stacked_cost_effects=true"):
        recalculate_finance_crisis_batch(
            request,
            baseline_inputs=_baseline_inputs(),
        )


def test_batch_percentage_is_baseline_relative_and_order_independent() -> None:
    def run(*, reverse: bool):
        return recalculate_finance_crisis_batch(
            FinanceCrisisBatchRequest(
                baseline_session_id=82,
                graph_id="CALC-RUN-82",
                changes=_batch_changes(
                    direct_operation=ChangeOperation.INCREASE_PERCENT,
                    direct_value=10,
                    reverse=reverse,
                ),
                allow_stacked_cost_effects=True,
            ),
            baseline_inputs=_baseline_inputs(),
        )

    forward = run(reverse=False)
    reversed_result = run(reverse=True)

    forward_cashflow = {
        row["month"]: row for row in forward.scenario_inputs["cashflow"]
    }
    assert forward_cashflow["2026-07"]["direct_cost"] == 222_000_000
    direct = next(
        change
        for change in forward.changes
        if change.target_key == "cashflow:2026-07:direct_cost"
    )
    assert direct.baseline_before == 200_000_000
    assert direct.change_after == 220_000_000
    assert direct.change_delta == 20_000_000
    assert direct.scenario_after == 222_000_000

    # 10% is evaluated from the immutable 200m baseline, not from 202m after
    # the estimated-cost allocation; otherwise this would be 222.2m.
    assert reversed_result.scenario_inputs == forward.scenario_inputs
    assert reversed_result.after == forward.after
    assert reversed_result.deltas == forward.deltas


def test_batch_schema_rejects_duplicate_targets_and_change_ids() -> None:
    changes = _batch_changes()
    duplicate_target = changes[1].model_copy(
        update={
            "change_id": "CHG-DIRECT-2",
            "target_key": changes[0].target_key,
        }
    )
    with pytest.raises(ValidationError, match="duplicate target_key"):
        FinanceCrisisBatchRequest(
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            changes=[changes[0], duplicate_target],
        )

    duplicate_id = changes[1].model_copy(
        update={"change_id": changes[0].change_id}
    )
    with pytest.raises(ValidationError, match="duplicate change_id"):
        FinanceCrisisBatchRequest(
            baseline_session_id=82,
            graph_id="CALC-RUN-82",
            changes=[changes[0], duplicate_id],
        )


def test_batch_rejects_set_on_overlapping_direct_cost_even_with_opt_in() -> None:
    request = FinanceCrisisBatchRequest(
        baseline_session_id=82,
        graph_id="CALC-RUN-82",
        changes=_batch_changes(
            direct_operation=ChangeOperation.SET,
            direct_value=220_000_000,
        ),
        allow_stacked_cost_effects=True,
    )

    with pytest.raises(ValueError, match="SET cannot be composed"):
        recalculate_finance_crisis_batch(
            request,
            baseline_inputs=_baseline_inputs(),
        )


def test_finance_log_is_supported_and_session_must_match() -> None:
    finance_log = {
        "session_id": 82,
        "stage": "finance",
        "baseline_inputs": _baseline_inputs(),
        "response": {"some": "baseline result"},
    }
    original = deepcopy(finance_log)

    result = run_finance_crisis(
        _request("cashflow:2026-06:direct_cost"),
        finance_log=finance_log,
    )

    assert result.baseline_session_id == 82
    assert finance_log == original

    wrong_session = deepcopy(finance_log)
    wrong_session["session_id"] = 83
    with pytest.raises(ValueError, match="does not match"):
        run_finance_crisis(
            _request("cashflow:2026-06:direct_cost"),
            finance_log=wrong_session,
        )


@pytest.mark.parametrize(
    ("operation", "value", "expected"),
    [
        (ChangeOperation.SET, 150, 150),
        (ChangeOperation.ADD, 50, 150),
        (ChangeOperation.SUBTRACT, 25, 75),
        (ChangeOperation.INCREASE_PERCENT, 15, 115),
        (ChangeOperation.DECREASE_PERCENT, 15, 85),
    ],
)
def test_apply_change_value_numeric_operations(
    operation: ChangeOperation,
    value: int,
    expected: int,
) -> None:
    unit = (
        "PERCENT"
        if operation
        in {
            ChangeOperation.INCREASE_PERCENT,
            ChangeOperation.DECREASE_PERCENT,
        }
        else "VND"
    )
    assert apply_change_value(100, operation, value, unit) == expected


def test_apply_change_value_date_and_text_operations() -> None:
    assert apply_change_value(
        "2026-07-01",
        ChangeOperation.SHIFT_DATE,
        10,
        "DAY",
    ) == "2026-07-11"
    assert apply_change_value(
        date(2026, 7, 1),
        ChangeOperation.SHIFT_DATE,
        -7,
        "DAYS",
    ) == date(2026, 6, 24)
    assert apply_change_value(
        "old terms",
        ChangeOperation.REPLACE,
        "new terms",
        "TEXT",
    ) == "new terms"


@pytest.mark.parametrize(
    ("crisis_request", "message"),
    [
        (
            _request(
                "order:ORD-404:estimated_cost",
                ChangeOperation.SET,
                1,
                "VND",
            ),
            "does not exist",
        ),
        (
            _request(
                "order:ORD-007:estimated_cost",
                ChangeOperation.SHIFT_DATE,
                10,
                "DAY",
            ),
            "cannot be applied",
        ),
        (
            _request(
                "cashflow:2026-06:direct_cost",
                ChangeOperation.INCREASE_PERCENT,
                15,
                "VND",
            ),
            "unit must be",
        ),
        (
            _request(
                "cashflow:2026-06:direct_cost",
                ChangeOperation.SUBTRACT,
                500_000_000,
                "VND",
            ),
            "cannot be negative",
        ),
    ],
)
def test_invalid_cost_changes_are_rejected(
    crisis_request: FinanceCrisisRequest,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        run_finance_crisis(
            crisis_request,
            baseline_inputs=_baseline_inputs(),
        )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            _payment_change().model_copy(
                update={"crisis_field": CrisisField.COST}
            ),
            "crisis_field=payment_change",
        ),
        (
            _payment_change().model_copy(
                update={"operation": ChangeOperation.SET}
            ),
            "only supports operation=REPLACE",
        ),
        (
            _payment_change().model_copy(update={"unit": "VND"}),
            "unit must be TEXT",
        ),
        (
            FinanceCrisisChange(
                change_id="CHG-PAYMENT-NUMERIC",
                target_key="contract:CON-005:payment_terms",
                operation=ChangeOperation.REPLACE,
                value=30,
                unit="TEXT",
                crisis_field=CrisisField.PAYMENT,
            ),
            "must be non-empty text",
        ),
    ],
)
def test_invalid_payment_terms_changes_are_rejected(
    change: FinanceCrisisChange,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        run_finance_crisis(
            FinanceCrisisRequest(
                baseline_session_id=82,
                graph_id="CALC-RUN-82",
                change=change,
            ),
            baseline_inputs=_baseline_inputs(),
        )


def test_requires_exactly_one_baseline_source() -> None:
    request = _request("cashflow:2026-06:direct_cost")
    baseline = _baseline_inputs()

    with pytest.raises(ValueError, match="exactly one"):
        run_finance_crisis(request)
    with pytest.raises(ValueError, match="exactly one"):
        run_finance_crisis(
            request,
            baseline_inputs=baseline,
            finance_log={"session_id": 82, "baseline_inputs": baseline},
        )


def test_cost_schema_rejects_an_unsupported_crisis_field() -> None:
    # deadline_change joined cost/payment as a Finance-applied change; only
    # scope_change from sheet 17 is still outside this schema.
    with pytest.raises(ValidationError, match="cost_change"):
        FinanceCrisisChange(
            change_id="CHG-002",
            target_key="cashflow:2026-06:direct_cost",
            operation=ChangeOperation.ADD,
            value=1,
            unit="VND",
            crisis_field=CrisisField.SCOPE,
        )


def test_cost_target_rejects_a_deadline_change() -> None:
    with pytest.raises(ValueError, match="cost_change"):
        run_finance_crisis(
            _request(
                "cashflow:2026-06:direct_cost",
                crisis_field=CrisisField.DEADLINE,
            ),
            baseline_inputs=_baseline_inputs(),
        )
