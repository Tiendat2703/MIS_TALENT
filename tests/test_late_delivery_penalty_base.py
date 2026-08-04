"""A penalty is priced on what was delivered late, not on the whole contract.

02_OPC_PROFILE carries ``late_delivery_penalty_rate`` and sheet 17 expects a
deadline Crisis Card to move "penalty exposure". The rate has no defined base, so
the base has to follow the announced slip: ORD-005 running ten days late is a
1,6 tỷ deliverable, not the 4,2 tỷ contract. Charging the contract value for a
single order overstated CON-004's exposure by 2,6 times.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.schema.handoff_packs import FinanceFeaturePack
from app.schema.risk_db_models import OrderRecord
from app.tools.RiskAgent import BuildRiskReport

RATE = 0.015
CONTRACT_VALUE = 4_200_000_000.0
ORD_005_REVENUE = 1_600_000_000.0
ORD_006_REVENUE = 1_500_000_000.0


@pytest.fixture(autouse=True)
def _fixed_rate(monkeypatch):
    monkeypatch.setattr(
        BuildRiskReport,
        "get_late_delivery_penalty_rate_impl",
        lambda: RATE,
    )


def _pack(**overrides) -> FinanceFeaturePack:
    base = dict(
        case_id="CASE-CON-004",
        contract_id="CON-004",
        company_id="OPC-001",
        generated_at=datetime(2026, 8, 4, tzinfo=UTC),
        source_record_ids=["CON-004"],
        contract_value=CONTRACT_VALUE,
        handoff_summary="Deterministic finance handoff for tests.",
    )
    base.update(overrides)
    return FinanceFeaturePack(**base)


def _orders() -> dict:
    return {
        "orders": [
            OrderRecord(
                order_id="ORD-005",
                contract_id="CON-004",
                order_revenue=ORD_005_REVENUE,
                status="Pending approval",
            ),
            OrderRecord(
                order_id="ORD-006",
                contract_id="CON-004",
                order_revenue=ORD_006_REVENUE,
                status="Planned",
            ),
        ]
    }


def _priced(**overrides):
    return BuildRiskReport._penalty_exposure(_pack(**overrides), _orders())


def test_one_late_order_is_priced_on_that_order():
    exposure, path = _priced(
        delivery_delay_days=10,
        delivery_slip_scope="ORDER",
        delivery_slip_record_ids=["ORD-005"],
    )
    assert exposure == pytest.approx(24_000_000.0)
    assert path == "06_ORDERS.order_revenue"


def test_two_late_orders_add_up():
    exposure, _ = _priced(
        delivery_delay_days=10,
        delivery_slip_scope="ORDER",
        delivery_slip_record_ids=["ORD-005", "ORD-006"],
    )
    assert exposure == pytest.approx(46_500_000.0)


def test_a_late_contract_end_date_is_priced_on_the_contract():
    exposure, path = _priced(
        delivery_delay_days=10,
        delivery_slip_scope="CONTRACT",
    )
    assert exposure == pytest.approx(63_000_000.0)
    assert path == "04_CONTRACTS.contract_value"


def test_an_unrecorded_scope_falls_back_to_the_contract():
    """Older scenarios stored only the day count; they must still price."""
    exposure, path = _priced(delivery_delay_days=10)
    assert exposure == pytest.approx(63_000_000.0)
    assert path == "04_CONTRACTS.contract_value"


def test_an_order_the_evidence_does_not_know_falls_back_rather_than_zero():
    exposure, path = _priced(
        delivery_delay_days=10,
        delivery_slip_scope="ORDER",
        delivery_slip_record_ids=["ORD-999"],
    )
    assert exposure == pytest.approx(63_000_000.0)
    assert path == "04_CONTRACTS.contract_value"


def test_no_governed_rate_means_no_invented_figure(monkeypatch):
    monkeypatch.setattr(
        BuildRiskReport,
        "get_late_delivery_penalty_rate_impl",
        lambda: None,
    )
    assert _priced(
        delivery_delay_days=10,
        delivery_slip_scope="ORDER",
        delivery_slip_record_ids=["ORD-005"],
    ) is None
