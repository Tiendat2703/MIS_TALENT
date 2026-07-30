from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

from app.schema.plannerAgent import (
    CrisisChange,
    CrisisDraft,
    CrisisPlannerOutput,
    PlannerContractBaseline,
    PlannerFundingBaseline,
    PlannerInvoiceBaseline,
    PlannerOrderBaseline,
)
from app.service.planner.scenario_materializer import (
    materialize_planner_scenario,
)
from app.tools.writeLogs import build_finance_baseline_snapshot


def _data() -> dict:
    return {
        "contracts": [{
            "contract_id": "CON-005",
            "customer_id": "CUS-001",
            "end_date": "2026-12-31",
            "payment_terms": "100% on delivery",
            "contract_value": 1_000_000_000,
            "status": "ACTIVE",
        }],
        "orders": [{
            "order_id": "ORD-007",
            "contract_id": "CON-005",
            "customer_id": "CUS-001",
            "service_id": "SVC-001",
            "status": "In progress",
            "order_date": "2026-07-01",
            "due_date": "2026-09-15",
            "order_revenue": 800_000_000,
            "estimated_cost": 568_000_000,
        }],
        "invoices": [{
            "invoice_id": "INV-007",
            "order_id": "ORD-007",
            "due_date": "2026-09-15",
            "status": "Unpaid",
            "invoice_amount": 100_000_000,
            "paid_date": None,
        }],
        "bank_txn": [],
        "cashflow": [
            {
                "month": month,
                "expected_cash_in": 500_000_000,
                "expected_cash_out": 300_000_000,
                "direct_cost": 150_000_000,
                "opex": 90_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 250_000_000,
            }
            for month in ("2026-07", "2026-08", "2026-09", "2026-10")
        ],
        "customers": [{"customer_id": "CUS-001"}],
        "services": [{"service_id": "SVC-001"}],
        "profile": {"target_gross_margin": 0.28},
        "source": "database",
        "scenario": None,
    }


def _draft(*changes: CrisisChange) -> CrisisDraft:
    now = datetime.now(UTC)
    return CrisisDraft(
        output=CrisisPlannerOutput(
            draft_id="draft-001",
            contract_id="CON-005",
            status="CONFIRMED",
            assistant_message="Confirmed",
            changes=list(changes),
        ),
        baseline=PlannerContractBaseline(
            contract_id="CON-005",
            end_date="2026-12-31",
            payment_terms="100% on delivery",
            orders=[
                PlannerOrderBaseline(
                    order_id="ORD-007",
                    due_date="2026-09-15",
                    status="In progress",
                    estimated_cost=568_000_000,
                )
            ],
            invoices=[
                PlannerInvoiceBaseline(
                    invoice_id="INV-007",
                    order_id="ORD-007",
                    due_date="2026-09-15",
                    status="Unpaid",
                    invoice_amount=100_000_000,
                )
            ],
            funding_requests=[
                PlannerFundingBaseline(
                    credit_case_id="CR-005",
                    requested_amount=500_000_000,
                    collateral_or_basis="Working capital for CON-005",
                )
            ],
        ),
        version=3,
        created_at=now,
        updated_at=now,
    )


def _change(category: str, change_id: str, **values) -> CrisisChange:
    return CrisisChange.model_validate({
        "change_id": change_id,
        "category": category,
        "source_text": f"source {category}",
        "confidence": 0.98,
        **values,
    })


def _materialize(draft: CrisisDraft):
    source = _data()
    snapshot = build_finance_baseline_snapshot(source)
    result = materialize_planner_scenario(
        draft,
        source,
        baseline_inputs=snapshot["baseline_inputs"],
        baseline_hash=snapshot["baseline_metadata"]["source_snapshot_hash"],
        baseline_session_id=82,
        scenario_id="CRISIS-PLN-001",
    )
    return source, result


def test_deadline_and_cost_changes_are_applied_and_audited_immutably() -> None:
    draft = _draft(
        _change(
            "deadline",
            "change-1",
            operation="DELAY_BY",
            value=10,
            unit="DAYS",
            scope="REMAINING_ORDERS",
        ),
        _change(
            "cost",
            "change-2",
            operation="INCREASE_BY",
            value=15,
            unit="PERCENT",
            scope="REMAINING_ORDERS",
        ),
    )

    source, (scenario, audits) = _materialize(draft)

    assert source == _data()
    assert scenario["orders"][0]["due_date"] == "2026-09-25"
    assert scenario["orders"][0]["estimated_cost"] == 653_200_000
    assert scenario["scenario"] == "CRISIS-PLN-001"
    changed_cells = {
        (row["change_id"], row["target_table"], row["target_column"])
        for row in audits
    }
    assert ("change-1", "orders", "due_date") in changed_cells
    assert ("change-2", "orders", "estimated_cost") in changed_cells
    assert ("change-2", "cashflow", "projected_closing_cash") in changed_cells


def test_payment_date_change_moves_cashflow_to_the_new_due_month() -> None:
    draft = _draft(
        _change(
            "payment",
            "change-1",
            operation="DELAY_BY",
            value=30,
            unit="DAYS",
            scope="UNPAID_INVOICES",
        )
    )

    _source, (scenario, audits) = _materialize(draft)

    assert scenario["invoices"][0]["due_date"] == "2026-10-15"
    cashflow = {row["month"]: row for row in scenario["cashflow"]}
    assert cashflow["2026-09"]["expected_cash_in"] == 400_000_000
    assert cashflow["2026-10"]["expected_cash_in"] == 600_000_000
    assert any(
        row["target_table"] == "invoice"
        and row["target_column"] == "due_date"
        for row in audits
    )


def test_funding_change_updates_credit_profile_and_run_local_contract() -> None:
    draft = _draft(
        _change(
            "funding_need",
            "change-1",
            operation="SET",
            value=2_000_000_000,
            unit="VND",
            scope="FUNDING_REQUEST",
        )
    )

    _source, (scenario, audits) = _materialize(draft)

    assert scenario["credit_profiles"][0]["requested_amount"] == 2_000_000_000
    assert scenario["contracts"][0]["requested_amount"] == 2_000_000_000
    assert {
        (row["target_table"], row["target_column"]) for row in audits
    } >= {
        ("credit_profile", "requested_amount"),
        ("run_local_contract", "requested_amount"),
    }
