"""A Crisis Card that pushes a delivery date back must show delivery risk.

The TeamPack maps ``deadline_change`` onto "contract/order due date" and expects
"Delivery risk, penalty exposure" on the dashboard. Targeting the due date was
already correct; the gap was on the other side. RR-007 reads
``delivery_delay_days``, which the Risk agent derives as *days an unfinished
order is past due as of the reference date*. An announced slip lands in the
future, so pushing a due date back makes the order **less** overdue: session
114's "CON-004 trễ 10 ngày cho ORD-005" moved ORD-005 from 2026-08-30 to
2026-09-09 and RR-007 reported ``observed_value: 0``, NOT_TRIGGERED.

The scenario now records the slip against the baseline commitment, which is the
number the rule is actually about.
"""

from __future__ import annotations

import pytest

from app.schema.finance_crisis import FinanceCrisisBatchResult
from app.service.finance_scenario_pack_service import _announced_delivery_slip


class _Change:
    """The applied-change shape the pack builder reads."""

    def __init__(self, target_kind, target_key, baseline_before, scenario_after):
        self.target_kind = target_kind
        self.target_key = target_key
        self.baseline_before = baseline_before
        self.scenario_after = scenario_after


ORDERS = {"ORD-005": "CON-004", "ORD-006": "CON-004", "ORD-007": "CON-005"}


def _slip(changes, contract_id="CON-004"):
    return _announced_delivery_slip(
        changes, contract_id=contract_id, order_contracts=ORDERS
    )


def test_the_real_session_114_card_yields_ten_days():
    assert _slip([
        _Change("ORDER_DUE_DATE", "order:ORD-005:due_date", "2026-08-30", "2026-09-09")
    ]) == 10


def test_a_contract_end_date_shift_counts_too():
    """Session 113 took this path: 'Hợp đồng CON-004 trễ 10 ngày'."""
    assert _slip([
        _Change("CONTRACT_END_DATE", "contract:CON-004:end_date", "2027-03-31", "2027-04-10")
    ]) == 10


def test_the_largest_slip_wins():
    assert _slip([
        _Change("ORDER_DUE_DATE", "order:ORD-005:due_date", "2026-08-30", "2026-09-09"),
        _Change("ORDER_DUE_DATE", "order:ORD-006:due_date", "2026-11-15", "2026-12-15"),
    ]) == 30


def test_another_contracts_order_is_ignored():
    assert _slip([
        _Change("ORDER_DUE_DATE", "order:ORD-007:due_date", "2026-09-15", "2026-09-25")
    ]) is None


def test_another_contracts_end_date_is_ignored():
    assert _slip([
        _Change("CONTRACT_END_DATE", "contract:CON-005:end_date", "2026-12-31", "2027-01-10")
    ]) is None


def test_pulling_a_deadline_in_is_not_a_delay():
    """`-7 days` is a valid Crisis value per the template; it is not late."""
    assert _slip([
        _Change("ORDER_DUE_DATE", "order:ORD-005:due_date", "2026-08-30", "2026-08-23")
    ]) is None


def test_a_cost_only_card_records_no_slip():
    assert _slip([
        _Change("ORDER_ESTIMATED_COST", "order:ORD-005:estimated_cost", 1216000000, 1398400000)
    ]) is None


def test_an_unparseable_date_is_skipped_not_fatal():
    assert _slip([
        _Change("ORDER_DUE_DATE", "order:ORD-005:due_date", "not-a-date", "2026-09-09")
    ]) is None


def test_the_slip_reaches_the_contract_pack():
    """End-to-end on the stored session 114 envelope."""
    import json

    from app.database.context_store import load_pipeline_context
    from app.database.repository import query_db
    from app.service.finance_scenario_pack_service import build_scenario_finance_pack

    rows = query_db(
        'SELECT "FinanceChange" AS fc FROM public.context WHERE "FinanceChange" IS NOT NULL '
        "ORDER BY session_id DESC LIMIT 1"
    ) or []
    if not rows:
        pytest.skip("No stored Crisis scenario; confirm a Crisis Card first")
    raw = rows[0]["fc"]
    entry = (json.loads(raw) if isinstance(raw, str) else raw)["scenarios"][0]
    if not any(
        item.get("target_kind") in {"ORDER_DUE_DATE", "CONTRACT_END_DATE"}
        for item in entry["result_payload"]["finance_result"]["changes"]
    ):
        pytest.skip("Latest scenario moved no delivery date")

    baseline = load_pipeline_context(int(entry["baseline_session_id"])).finance_pack
    result = FinanceCrisisBatchResult.model_validate(
        entry["result_payload"]["finance_result"]
    )
    pack = build_scenario_finance_pack(baseline, result, entry["scenario_id"]).packs[0]
    assert pack.delivery_delay_days is not None
    assert pack.delivery_delay_days > 0


def test_rr007_threshold_is_still_seven():
    """The fix must not quietly move the rule's own boundary."""
    from app.database.repository import query_db

    rules = query_db(
        "SELECT trigger_condition FROM public.risk_rule WHERE rule_id = 'RR-007'"
    ) or []
    if not rules:
        pytest.skip("RR-007 is not configured in this database")
    assert "7" in rules[0]["trigger_condition"]
