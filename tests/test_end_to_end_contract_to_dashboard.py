"""End-to-end contract: pick a contract, run the agents, apply a Crisis Card, read the dashboard.

These are contract tests over the HTTP surface and the ``public.context`` row
shape. They deliberately do not invoke the LLM agents: a pipeline run costs
money, takes minutes and mutates shared data, so the agent turn itself is
covered by the pipeline tests. What is asserted here is the wiring each stage
depends on, which is where this flow has actually broken before:

* the baseline the Planner picks must cover the draft's contract,
* the three change columns must be readable back as an after-state,
* the comparison the dashboard renders must be derivable from the context row
  alone, with no separate audit table.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import api as api_module
from app.database import context_store

client = TestClient(api_module.app)


def _context_rows():
    from app.database.repository import query_db

    return query_db(
        """
        SELECT session_id,
               (finance_pack IS NOT NULL) AS has_finance,
               (risk_pack IS NOT NULL) AS has_risk,
               (decision_pack IS NOT NULL) AS has_decision,
               ("FinanceChange" IS NOT NULL) AS has_finance_change,
               finance_pack::jsonb -> 'contract_ids' AS contract_ids
        FROM public.context
        ORDER BY session_id DESC
        """
    ) or []


@pytest.fixture(scope="module")
def baseline_row():
    rows = [row for row in _context_rows() if row["has_finance"] and row["has_risk"] and row["has_decision"]]
    if not rows:
        pytest.skip("No completed pipeline context; run the pipeline once first")
    return rows[0]


@pytest.fixture(scope="module")
def scenario_id(baseline_row):
    response = client.get(f"/runs/{baseline_row['session_id']}/crisis-scenarios")
    assert response.status_code == 200
    scenarios = response.json()
    if not scenarios:
        pytest.skip("No Crisis scenario on this baseline; confirm a Crisis Card first")
    return scenarios[0]["scenario_id"]


# --- Stage 1: choose a contract, agents persist the three packs ---------------

def test_contract_catalog_is_selectable():
    """The picker needs contracts before anything downstream can run."""
    response = client.get("/data-catalog/contracts")
    assert response.status_code == 200
    contracts = response.json()["contracts"]
    assert contracts, "public.contract is empty"
    assert all(item.get("contract_id") for item in contracts)


def test_completed_run_persists_all_three_packs(baseline_row):
    assert baseline_row["has_finance"]
    assert baseline_row["has_risk"]
    assert baseline_row["has_decision"]


def test_run_endpoint_exposes_the_packs_the_dashboard_reads(baseline_row):
    response = client.get(f"/runs/{baseline_row['session_id']}")
    assert response.status_code == 200
    payload = response.json()
    for key in ("finance_pack", "risk_pack", "decision_pack"):
        assert payload.get(key), f"{key} missing from /runs/{{id}}"
    cashflow = payload["finance_pack"]["baseline_inputs"]["cashflow"]
    assert cashflow, "cashflow drives the dashboard chart and must be present"
    assert all("month" in row for row in cashflow)


# --- Stage 2: Crisis Card writes the three change columns --------------------

def test_planner_baseline_resolution_follows_the_contract(baseline_row):
    """Picking the newest run regardless of contract used to fail as a 422.

    The newest completed run may cover a different contract; resolution has to
    return one that actually contains the draft's contract.
    """
    contract_id = (baseline_row["contract_ids"] or [None])[0]
    assert contract_id, "baseline finance pack has no contract_ids"

    resolved = context_store.load_latest_baseline_session_id(contract_id)
    response = client.get(f"/runs/{resolved}")
    assert response.status_code == 200
    assert contract_id in response.json()["finance_pack"]["contract_ids"]


def test_unknown_contract_reports_a_missing_baseline():
    with pytest.raises(LookupError, match="No completed pipeline context covers"):
        context_store.load_latest_baseline_session_id("CON-DOES-NOT-EXIST")


def test_confirmed_scenario_writes_the_three_change_columns(baseline_row, scenario_id):
    packs = context_store.__dict__  # keep import local to the store under test
    from app.database.crisis_scenario_store import load_crisis_scenario_packs

    assert packs is not None
    after = load_crisis_scenario_packs(baseline_row["session_id"], scenario_id)
    assert after["finance_pack"], "FinanceChange holds the scenario Finance pack"
    # Risk/Decision are written by the downstream run; a scenario whose
    # downstream never completed leaves them null, which the dashboard reports
    # rather than hides.
    assert "risk_pack" in after
    assert "decision_pack" in after


# --- Stage 3: dashboard reads before and after -------------------------------

def test_dashboard_lists_the_contract_with_its_session(baseline_row):
    response = client.get("/dashboard?latest_only=true")
    assert response.status_code == 200
    contracts = response.json()["contracts"]
    assert contracts
    assert any(item.get("session_id") for item in contracts), (
        "the workspace maps runId from session_id"
    )


def test_comparison_is_derivable_from_the_context_row(scenario_id):
    response = client.get(f"/crisis/scenarios/{scenario_id}/comparison")
    assert response.status_code == 200
    payload = response.json()

    for side in ("before", "after"):
        assert side in payload
        assert set(payload[side]) >= {"finance_pack", "risk_pack", "decision_pack"}

    assert payload["before"]["finance_pack"], "baseline packs come from the context row"
    assert payload["after"]["finance_pack"], "after comes from FinanceChange"
    # The field-level diff is read from the stored scenario, not from a separate
    # audit table that some deployments have not migrated.
    assert isinstance(payload["changes"], list)


def test_comparison_reports_a_missing_scenario_as_404():
    response = client.get("/crisis/scenarios/CRISIS-DOES-NOT-EXIST/comparison")
    assert response.status_code == 404


def test_crisis_moves_the_numbers_the_dashboard_charts(scenario_id):
    """Before and after must differ somewhere, or compare has nothing to show.

    Not necessarily in cashflow: the TeamPack's ``deadline_change`` is a valid
    Crisis field whose recorded ``cashflow_effect`` is NONE, so a delivery-date
    card legitimately leaves the cash series untouched and shows up as delivery
    risk instead. Cashflow is asserted only when the card actually moved cost.
    """
    payload = client.get(f"/crisis/scenarios/{scenario_id}/comparison").json()

    def closing(side: str) -> list:
        pack = payload[side]["finance_pack"] or {}
        return [
            row.get("projected_closing_cash")
            for row in (pack.get("baseline_inputs") or {}).get("cashflow") or []
        ]

    before, after = closing("before"), closing("after")
    assert before and after, "both sides need a cashflow series"
    assert len(before) == len(after), "compare pairs months by index"

    changes = payload["changes"]
    assert changes, "a Crisis Card that changes nothing is not a scenario"
    moved_cost = any(
        "cost" in str(item.get("crisis_field") or item.get("target_column") or "").lower()
        for item in changes
    )
    if moved_cost:
        assert before != after, "a cost change must reach the cashflow series"


def test_risk_severity_survives_the_null_top_level_fields(scenario_id):
    """Real packs leave overall_risk_level null and carry summary.highest_severity.

    Reading only the top-level fields made the dashboard show no risk level, and
    the contract badge defaulted to "low" for a CRITICAL contract.
    """
    payload = client.get(f"/crisis/scenarios/{scenario_id}/comparison").json()
    packs = (payload["before"]["risk_pack"] or {}).get("packs") or []
    if not packs:
        pytest.skip("baseline has no risk pack")
    summary = packs[0].get("summary") or {}
    resolved = (
        packs[0].get("highest_contract_triggered_severity")
        or packs[0].get("overall_risk_level")
        or summary.get("highest_severity")
    )
    assert resolved, "no field carries a severity; the dashboard would show nothing"


def test_the_margin_rule_reads_the_figure_a_cost_card_moves(scenario_id):
    """RR-003 must score the recalculated margin, not the rate agreed at signing.

    ``04_CONTRACTS.gross_margin`` is frozen for the life of the contract, so a
    rule reading it would report an unchanged margin after a cost_change Crisis
    Card while the dashboard shows the recalculated one collapsing. The rule
    text and its 0.28 threshold stay exactly as 13_RISK_RULES ships them; only
    the evidence it reads is scoped to the recalculated figure.
    """
    # The stored Risk pack was written by whichever build was current when the
    # scenario ran, so the evidence is resolved again here against the real
    # Finance packs the comparison endpoint serves.
    from app.schema.handoff_packs import FinanceFeaturePack
    from app.tools.RiskAgent.BuildRiskReport import _margin_metric

    payload = client.get(f"/crisis/scenarios/{scenario_id}/comparison").json()
    resolved = {}
    for side in ("before", "after"):
        packs = (payload[side]["finance_pack"] or {}).get("packs") or []
        if not packs:
            pytest.skip(f"{side} has no Finance pack")
        pack = FinanceFeaturePack.model_validate(packs[0])
        if not ((pack.finance_details or {}).get("contract_margin") or {}).get("margin_pct"):
            pytest.skip("no order covers this contract, so only the agreed rate exists")
        resolved[side] = _margin_metric(pack, "gross_margin")

    for side, evidence in resolved.items():
        assert evidence.scope == "CONTRACT_RECALCULATED", side
        assert evidence.paths == ["finance_details.contract_margin.margin_pct"], side
        # The agreed rate stays beside it so the audit shows the move away from
        # it rather than replacing it silently.
        assert set(evidence.observed_metrics) == {
            "recalculated_gross_margin_rate",
            "expected_gross_margin_rate",
        }, side
        assert evidence.value == evidence.observed_metrics["recalculated_gross_margin_rate"]


# --- One scenario per contract ------------------------------------------------

def test_a_rerun_supersedes_the_previous_scenario_for_that_contract():
    """Re-running a Crisis Card must not stack another entry on the same contract."""
    from app.database.crisis_scenario_store import (
        _drop_scenarios,
        _entry_contract_ids,
        _prune_superseded_scenarios,
    )

    finance = {
        "scenarios": [
            {"scenario_id": "S-OTHER", "finance_pack": {"contract_ids": ["CON-004"]}},
            {"scenario_id": "S-OLD", "finance_pack": {"contract_ids": ["CON-005"]}},
            {"scenario_id": "S-NEW", "finance_pack": {"contract_ids": ["CON-005"]}},
        ]
    }
    removed = _prune_superseded_scenarios(finance, {"CON-005"}, "S-NEW")

    assert removed == {"S-OLD"}
    assert [item["scenario_id"] for item in finance["scenarios"]] == ["S-OTHER", "S-NEW"]

    # Risk and Decision must drop exactly the same runs or the columns diverge.
    for column in ({"scenarios": [{"scenario_id": sid} for sid in ("S-OTHER", "S-OLD", "S-NEW")]},):
        _drop_scenarios(column, removed)
        assert [item["scenario_id"] for item in column["scenarios"]] == ["S-OTHER", "S-NEW"]

    assert _entry_contract_ids(finance["scenarios"][0]) == {"CON-004"}


def test_pruning_never_touches_a_scenario_without_a_shared_contract():
    from app.database.crisis_scenario_store import _prune_superseded_scenarios

    finance = {"scenarios": [{"scenario_id": "S-A", "finance_pack": {"contract_ids": ["CON-001"]}}]}
    assert _prune_superseded_scenarios(finance, {"CON-005"}, "S-NEW") == set()
    assert len(finance["scenarios"]) == 1


def test_pruning_is_a_noop_when_the_contract_is_unknown():
    """An entry with no recorded contract must never be swept away by accident."""
    from app.database.crisis_scenario_store import _prune_superseded_scenarios

    finance = {"scenarios": [{"scenario_id": "S-A"}]}
    assert _prune_superseded_scenarios(finance, set(), "S-NEW") == set()
    assert len(finance["scenarios"]) == 1
