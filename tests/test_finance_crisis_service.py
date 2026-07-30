from __future__ import annotations

from copy import deepcopy
from datetime import date

import pytest
from pydantic import ValidationError

from app.schema.calculation_graph import ChangeOperation, CrisisField
from app.schema.finance_crisis import (
    FinanceCrisisChange,
    FinanceCrisisRequest,
)
from app.service.finance_crisis_service import (
    apply_change_value,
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
        "contracts": [{"contract_id": "CON-005"}],
        "services": [{"service_id": "SVC-001"}],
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
            source_text="Chi phí tăng 15%",
            parse_confidence=0.97,
        ),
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


def test_cost_schema_rejects_another_crisis_field() -> None:
    with pytest.raises(ValidationError, match="cost_change"):
        FinanceCrisisChange(
            change_id="CHG-002",
            target_key="cashflow:2026-06:direct_cost",
            operation=ChangeOperation.ADD,
            value=1,
            unit="VND",
            crisis_field=CrisisField.DEADLINE,
        )
