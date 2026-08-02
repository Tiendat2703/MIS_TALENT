"""A scenario Finance pack must not contradict itself.

Two defects showed up on session 113, whose Crisis Card was "CON-004 trễ 10 ngày
và chi phí các đơn hàng còn lại tăng 15%":

* the 10-day shift reached ``baseline_inputs.contracts`` but not the contract
  pack, so one scenario carried two different end dates and a ``tenor`` that
  matched neither;
* ``portfolio_analysis.handoff_summary`` was a verbatim copy of the baseline
  prose, still quoting the pre-crisis funding need and margin while
  ``key_facts`` in the same pack held the recalculated ones.

Both are contract-scope: the sentence names the contract's own revenue, cost and
margin, and the dates are the contract's.
"""

from __future__ import annotations

import pytest

from app.service.finance_scenario_pack_service import (
    _scenario_portfolio_handoff_summary,
    _sync_contract_dates,
)


# The real shift from session 113.
BASELINE_END = "2027-03-31"
SCENARIO_END = "2027-04-10"


def _pack() -> dict:
    return {
        "contract_id": "CON-004",
        "start_date": "2026-06-01",
        "end_date": BASELINE_END,
        "tenor": f"2026-06-01 to {BASELINE_END}",
    }


def test_shifted_end_date_reaches_the_contract_pack():
    pack = _pack()
    _sync_contract_dates(pack, {"contract_id": "CON-004", "end_date": SCENARIO_END})
    assert pack["end_date"] == SCENARIO_END


def test_tenor_follows_the_shifted_date():
    """A stale tenor disagrees with both the pack and baseline_inputs."""
    pack = _pack()
    _sync_contract_dates(pack, {"contract_id": "CON-004", "end_date": SCENARIO_END})
    assert pack["tenor"] == f"2026-06-01 to {SCENARIO_END}"


def test_an_explicit_tenor_still_wins():
    """Same precedence the baseline builder applies."""
    pack = _pack()
    _sync_contract_dates(
        pack,
        {"contract_id": "CON-004", "end_date": SCENARIO_END, "tenor": "10 months"},
    )
    assert pack["tenor"] == "10 months"


def test_a_contract_the_crisis_did_not_move_keeps_its_dates():
    pack = _pack()
    _sync_contract_dates(pack, {"contract_id": "CON-004"})
    assert pack["end_date"] == BASELINE_END
    assert pack["tenor"] == f"2026-06-01 to {BASELINE_END}"


def test_portfolio_summary_quotes_the_recalculated_figures():
    """The baseline said 710.000.000 and 27,62%; the scenario must not."""
    summary = _scenario_portfolio_handoff_summary(
        scenario_id="CRISIS-PLN-TEST",
        liquidity={
            "funding_need": 887_400_000.0,
            "max_reserve_gap": 887_400_000.0,
            "months_below_reserve": ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"],
            "months_negative_cash": ["2026-06", "2026-07", "2026-08", "2026-10", "2026-11"],
        },
        margin={
            "portfolio_margin_pct": 0.2108,
            "target_margin_pct": 0.28,
            "margin_gap": -0.0692,
        },
    )
    assert "887400000" in summary.replace(".0", "")
    assert "0.2108" in summary
    assert "months_negative_cash=5" in summary
    assert "710000000" not in summary
    assert "0.2762" not in summary


def test_portfolio_summary_survives_a_missing_margin_run():
    """Only the calculators the graph required actually run."""
    summary = _scenario_portfolio_handoff_summary(
        scenario_id="CRISIS-PLN-TEST",
        liquidity={"funding_need": 1, "max_reserve_gap": 1},
        margin=None,
    )
    assert "funding_need=1" in summary
    assert "portfolio_margin_pct" not in summary


@pytest.mark.parametrize("field", ["start_date", "end_date"])
def test_both_endpoints_can_shift(field):
    pack = _pack()
    _sync_contract_dates(pack, {"contract_id": "CON-004", field: "2026-12-25"})
    assert pack[field] == "2026-12-25"
