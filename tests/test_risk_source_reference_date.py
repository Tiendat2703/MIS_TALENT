"""``AppContext`` carries the as-of date as text; Risk subtracts it from dates.

Without normalization, ``delivery_delay_days`` raises
``'<' not supported between instances of 'datetime.date' and 'str'`` on the
first unfinished order, which is exactly what a Crisis scenario always sends
because it derives its reference date from ``invoice_reference_date``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.schema.handoff_packs import FinanceFeaturePack
from app.tools.pipeline import _as_reference_date, _risk_source_from_run_data


def _finance_pack() -> FinanceFeaturePack:
    return FinanceFeaturePack(
        case_id="CASE-CON-005",
        contract_id="CON-005",
        company_id="OPC-001",
        generated_at=datetime.now(UTC),
        contract_name="Trade documentation workflow",
        source_record_ids=["CON-005", "ORD-007"],
        handoff_summary="Finance baseline for CON-005.",
        finance_details={},
    )


def _run_data() -> dict:
    return {
        "bank_txn": [],
        "orders": [
            {
                "order_id": "ORD-007",
                "contract_id": "CON-005",
                "customer_id": "CUS-008",
                "order_date": "2026-07-01",
                "due_date": "2026-09-15",
                "status": "Planned",
                "service_id": "SVC-005",
                "order_revenue": 800_000_000,
                "estimated_cost": 568_000_000,
            }
        ],
    }


def test_iso_text_reference_date_becomes_a_date() -> None:
    assert _as_reference_date("2026-08-31") == date(2026, 8, 31)
    assert _as_reference_date(date(2026, 8, 31)) == date(2026, 8, 31)
    assert _as_reference_date(None) is None
    assert _as_reference_date("  ") is None


def test_invalid_reference_date_fails_loudly() -> None:
    with pytest.raises(ValueError, match="ISO date"):
        _as_reference_date("31/08/2026")


def test_risk_source_hands_risk_a_comparable_reference_date() -> None:
    evidence = _risk_source_from_run_data(
        _run_data(),
        _finance_pack(),
        "2026-08-31",
    )

    reference_date = evidence["reference_date"]
    order = evidence["orders"][0]
    assert reference_date == date(2026, 8, 31)
    # The comparison that used to raise inside _delivery_delay_metric.
    assert (order.due_date < reference_date) is False
