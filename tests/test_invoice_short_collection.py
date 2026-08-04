"""A customer paying only part of an open invoice.

``17_CRISIS_CARD_TEMPLATE`` allows ``payment_change`` to arrive as ``Terms/date/%``.
The date form moves a receipt between months; the percentage form is about how
much of it arrives at all. 07_INVOICES holds one row per order carrying the whole
amount, so the shortfall is expressed on that amount rather than by inventing
instalment rows the workbook does not have.
"""

from __future__ import annotations

import pytest

from app.service.finance_crisis_service import recalculate_finance_crisis_batch

_BASELINE = {
    "contracts": [{
        "contract_id": "CON-004",
        "contract_value": 4_200_000_000,
        "gross_margin": 0.24,
        "payment_terms": "Performance bond required",
        "start_date": "2026-06-01",
        "end_date": "2027-03-31",
    }],
    "orders": [{
        "order_id": "ORD-005",
        "contract_id": "CON-004",
        "order_date": "2026-06-18",
        "due_date": "2026-08-30",
        "order_revenue": 1_600_000_000,
        "estimated_cost": 1_216_000_000,
        "status": "Pending approval",
    }],
    "invoices": [{
        "invoice_id": "INV-005",
        "order_id": "ORD-005",
        "issue_date": "2026-08-30",
        "due_date": "2026-09-29",
        "invoice_amount": 1_600_000_000,
        "status": "Not issued",
        "paid_date": None,
    }],
    "cashflow": [
        {
            "month": month,
            "expected_cash_in": cash_in,
            "expected_cash_out": 0,
            "direct_cost": 0,
            "cash_reserve_minimum": 550_000_000,
            "projected_closing_cash": closing,
        }
        for month, cash_in, closing in (
            ("2026-09", 1_600_000_000, 350_000_000),
            ("2026-10", 800_000_000, 150_000_000),
        )
    ],
    "profile": {"target_gross_margin": 0.28},
}


def _run(*changes):
    return recalculate_finance_crisis_batch(
        {
            "baseline_session_id": 1,
            "graph_id": "G-1",
            "changes": [
                {
                    "change_id": f"change-{index}",
                    "planner_change_id": f"change-{index}",
                    "crisis_field": "payment_change",
                    "source_text": "test",
                    "parse_confidence": 1.0,
                    **change,
                }
                for index, change in enumerate(changes, start=1)
            ],
        },
        baseline_inputs=_BASELINE,
    )


def _cash_in(result):
    return {
        row["month"]: row["expected_cash_in"]
        for row in result.scenario_inputs["cashflow"]
    }


_SHORT_40 = {
    "target_key": "invoice:INV-005:invoice_amount",
    "operation": "DECREASE_PERCENT",
    "value": 40.0,
    "unit": "PERCENT",
}
_LATE_30 = {
    "target_key": "invoice:INV-005:due_date",
    "operation": "SHIFT_DATE",
    "value": 30.0,
    "unit": "DAYS",
}


def test_collecting_sixty_percent_removes_the_shortfall_from_the_due_month():
    result = _run(_SHORT_40)

    assert result.calculators_run == ["liquidity_funding"]
    # The uncollected 640.000.000 leaves September and is not re-booked: the
    # card says the customer paid short, not when the rest arrives.
    assert _cash_in(result) == {"2026-09": 960_000_000, "2026-10": 800_000_000}
    invoice = result.scenario_inputs["invoices"][0]
    assert invoice["invoice_amount"] == 960_000_000
    assert invoice["due_date"] == "2026-09-29"


def test_paying_short_and_late_moves_the_reduced_amount_only_once():
    """Reading the invoiced figure for the date move would double-count.

    The shortfall leaves September and the full 1,6 tỷ would then travel to
    October, so October gains money the customer never paid.
    """
    result = _run(_SHORT_40, _LATE_30)

    cash_in = _cash_in(result)
    assert cash_in["2026-09"] == 0
    assert cash_in["2026-10"] == 800_000_000 + 960_000_000
    assert result.scenario_inputs["invoices"][0]["due_date"] == "2026-10-29"


def test_the_order_of_the_two_changes_does_not_matter():
    assert _cash_in(_run(_SHORT_40, _LATE_30)) == _cash_in(_run(_LATE_30, _SHORT_40))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {**_SHORT_40, "operation": "INCREASE_PERCENT"},
            "cannot collect more than its invoiced amount",
        ),
        (
            {**_SHORT_40, "value": 0.0},
            "does not change invoice",
        ),
        (
            {
                "target_key": "invoice:INV-005:invoice_amount",
                "operation": "SET",
                "value": -1.0,
                "unit": "VND",
            },
            "cannot be negative",
        ),
        (
            {**_SHORT_40, "operation": "SHIFT_DATE", "unit": "DAYS"},
            "cannot be applied to an invoice amount",
        ),
        (
            {**_SHORT_40, "crisis_field": "cost_change"},
            "requires crisis_field=payment_change",
        ),
    ],
)
def test_an_impossible_collection_is_rejected_before_anything_recalculates(
    change, message
):
    with pytest.raises(ValueError, match=message):
        _run(change)


def test_a_cost_card_is_untouched_by_the_new_invoice_branch():
    """The new target must not divert any change that is not about an invoice."""
    result = recalculate_finance_crisis_batch(
        {
            "baseline_session_id": 1,
            "graph_id": "G-1",
            "changes": [{
                "change_id": "change-1",
                "planner_change_id": "change-1",
                "crisis_field": "cost_change",
                "source_text": "test",
                "parse_confidence": 1.0,
                "target_key": "order:ORD-005:estimated_cost",
                "operation": "INCREASE_PERCENT",
                "value": 15.0,
                "unit": "PERCENT",
            }],
        },
        baseline_inputs=_BASELINE,
    )

    assert "margin_analysis" in result.calculators_run
    assert result.scenario_inputs["orders"][0]["estimated_cost"] == 1_398_400_000
    # A cost card must not touch a receipt.
    assert _cash_in(result) == {"2026-09": 1_600_000_000, "2026-10": 800_000_000}
