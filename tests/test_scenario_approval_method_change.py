"""A Crisis Card that moves payment terms changes which bank call is needed.

``funding_need_type`` selects the precheck tool *and* its arguments. If a
scenario switches the contract from a performance bond to trade finance, the
request pending on the baseline is for a method the scenario has invalidated,
and approving it there fires the wrong call. The approval endpoint cannot fix
that on its own: ``funding_need_type``, ``selected_bank_product_id`` and
``selected_bank_product_name`` are immutable during a continuation, so an
approval may never quietly switch the banking product.

The comparison endpoint therefore reports both sides' real specs plus a
``method_changed`` flag, which the dashboard turns into a warning on both tabs.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import api as api_module
from app.database.context_store import load_latest_baseline_session_id, load_pipeline_context
from app.service.approval import IMMUTABLE_TARGET_FIELDS
from app.service.credit_profile import load_contract_credit_profiles
from app.service.precheck_approval import build_precheck_approval_specs

client = TestClient(api_module.app)


@pytest.fixture(scope="module")
def baseline():
    from app.database.repository import query_db

    rows = query_db(
        """
        SELECT session_id FROM public.context
        WHERE finance_pack IS NOT NULL AND risk_pack IS NOT NULL
          AND decision_pack IS NOT NULL
        ORDER BY session_id DESC LIMIT 1
        """
    ) or []
    if not rows:
        pytest.skip("No completed pipeline context; run the pipeline once first")
    record = load_pipeline_context(int(rows[0]["session_id"]))
    if not record.decision_pack.decisions:
        pytest.skip("Decision pack carries no card")
    return record


def _spec_for(record, need_type: str):
    decisions = record.decision_pack.model_copy(deep=True)
    decisions.decisions[0].funding_need_type = need_type
    profiles = load_contract_credit_profiles(list(record.finance_pack.contract_ids))
    specs = build_precheck_approval_specs(decisions, record.finance_pack, profiles)
    return specs[0] if specs else None


def test_each_payment_method_selects_a_different_tool(baseline):
    tools = {
        need: (_spec_for(baseline, need) or {}).get("tool")
        for need in ("PERFORMANCE_BOND", "TRADE_FINANCE", "WORKING_CAPITAL")
    }
    assert tools == {
        "PERFORMANCE_BOND": "precheck_performance_bond",
        "TRADE_FINANCE": "precheck_trade_finance",
        "WORKING_CAPITAL": "precheck_micro_credit",
    }


def test_the_arguments_differ_too(baseline):
    """Not just a renamed call: the bank receives a different payload."""
    bond = _spec_for(baseline, "PERFORMANCE_BOND")
    trade = _spec_for(baseline, "TRADE_FINANCE")
    capital = _spec_for(baseline, "WORKING_CAPITAL")
    if not (bond and trade and capital):
        pytest.skip("This contract produces no actionable precheck request")

    assert "supplier_docs" in trade["arguments"]
    assert "supplier_docs" not in bond["arguments"]
    assert "receivable_list" in capital["arguments"]
    assert "receivable_list" not in bond["arguments"]


def test_approval_may_not_switch_the_banking_product():
    """Why the warning is needed instead of letting the approval adapt."""
    assert {
        "funding_need_type",
        "selected_bank_product_id",
        "selected_bank_product_name",
    } <= IMMUTABLE_TARGET_FIELDS


def test_comparison_reports_both_sides(baseline):
    contract_id = list(baseline.finance_pack.contract_ids)[0]
    session_id = load_latest_baseline_session_id(contract_id)
    response = client.get(
        f"/runs/{session_id}/comparison", params={"contract_id": contract_id}
    )
    if response.status_code == 404:
        pytest.skip("No Crisis scenario on this contract; confirm a Crisis Card first")
    assert response.status_code == 200

    change = response.json()["approval_change"]
    assert set(change) == {"method_changed", "before", "after"}
    assert isinstance(change["method_changed"], bool)
    for side in ("before", "after"):
        if change[side] is None:
            continue
        assert set(change[side]) == {
            "tool",
            "arguments",
            "funding_need_type",
            "bank_product_id",
            "bank_product_name",
            "capital_need",
        }


def test_an_unchanged_method_is_not_flagged(baseline):
    """A cost-only Crisis Card must not raise a false alarm on the bank gate."""
    contract_id = list(baseline.finance_pack.contract_ids)[0]
    session_id = load_latest_baseline_session_id(contract_id)
    response = client.get(
        f"/runs/{session_id}/comparison", params={"contract_id": contract_id}
    )
    if response.status_code == 404:
        pytest.skip("No Crisis scenario on this contract")

    change = response.json()["approval_change"]
    before, after = change["before"], change["after"]
    if not (before and after):
        pytest.skip("One side produces no request; nothing to compare")
    if before["tool"] == after["tool"] and before["arguments"] == after["arguments"]:
        assert change["method_changed"] is False
