"""Sheet ``17_CRISIS_CARD_TEMPLATE`` end-to-end mapping for CON-005.

Every fixture value below is the organizer's TeamPack v3 data so each test is a
runnable example of one crisis_field row:

    deadline_change          +10 days           contract/order due date
    cost_change              +15%               estimated_cost/direct_cost
    payment_change           delayed 30 days    invoice due date
    finance_condition_change +5 pp collateral   bank product / credit profile
"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.database.context_store import PipelineContextRecord
from app.schema.crisis_scenario import CrisisBatchScenarioCreateRequest
from app.schema.decisionAgent import DecisionBatchOutput, DecisionCardOutput
from app.schema.handoff_packs import (
    FinanceBatchPack,
    FinanceFeaturePack,
    RiskBatchPack,
)
from app.schema.plannerAgent import (
    CrisisChange,
    CrisisDraft,
    CrisisPlannerOutput,
    PlannerContractBaseline,
    PlannerFundingBaseline,
    PlannerInvoiceBaseline,
    PlannerOrderBaseline,
)
from app.service import crisis_scenario_service
from app.service.calculation_graph_service import (
    get_impacted_nodes_from_pack,
    parse_calculation_graph_from_context,
)
from app.service.planner.crisis_adapter import build_planner_crisis_request
from app.service.scenario_overrides import activate_scenario_overrides
from app.tools.DecisionAgent.GetBankProduct import load_bank_product_catalog
from app.tools.RiskAgent.GetRiskControls import get_contract_orders_impl
from app.tools.writeLogs import build_finance_baseline_snapshot
from tests.test_calculation_graph_parser import _baseline_logs

BASELINE_SESSION_ID = 82
GRAPH_ID = "CALC-RUN-82"

# 11_BANK_PRODUCTS, restricted to the rows a CON-005 trade case can reach.
BANK_PRODUCTS = [
    {
        "bank_product_id": "BANKPROD-002",
        "bank": "VietinBank",
        "product_name": "Performance bond",
        "target_segment": "SME/Enterprise",
        "description": "Guarantee for contract execution",
        "annual_rate_or_fee": 0.012,
        "processing_fee_rate": 0.0,
        "collateral_ratio": 0.2,
        "minimum_amount": 300_000_000,
        "automation_level": "Human approval",
        "fit_note": "Evaluate from published criteria",
    },
    {
        "bank_product_id": "BANKPROD-003",
        "bank": "VietinBank",
        "product_name": "Trade finance/LC workflow",
        "target_segment": "Trade SME",
        "description": "LC and international payment support",
        "annual_rate_or_fee": 0.015,
        "processing_fee_rate": 0.0,
        "collateral_ratio": 0.25,
        "minimum_amount": 500_000_000,
        "automation_level": "Human approval",
        "fit_note": "Evaluate from published criteria",
    },
    {
        "bank_product_id": "BANKPROD-004",
        "bank": "VietinBank",
        "product_name": "SME working capital line",
        "target_segment": "SME",
        "description": "Short-term credit line",
        "annual_rate_or_fee": 0.105,
        "processing_fee_rate": 0.005,
        "collateral_ratio": 0.15,
        "minimum_amount": 500_000_000,
        "automation_level": "Human approval",
        "fit_note": "Evaluate from published criteria",
    },
]

# 10_CREDIT_PROFILE row whose basis names CON-005.
CREDIT_PROFILES = [
    {
        "credit_case_id": "CR-003",
        "company_id": "OPC-001",
        "request_type": "Trade finance/LC support",
        "requested_amount": 650_000_000,
        "tenor": "4 months",
        "collateral_or_basis": "CON-005 documentation",
        "eligibility_score": 0.56,
        "precheck_note": "Missing supplier confirmation",
        "approval_status": "Review",
    }
]


def _cashflow(
    month: str,
    cash_in: float,
    cash_out: float,
    direct_cost: float,
    opex: float,
    closing: float,
) -> dict:
    return {
        "month": month,
        "expected_cash_in": cash_in,
        "expected_cash_out": cash_out,
        "direct_cost": direct_cost,
        "opex": opex,
        "cash_reserve_minimum": 550_000_000,
        "projected_closing_cash": closing,
    }


def _context_record() -> PipelineContextRecord:
    finance, _, _ = _baseline_logs()
    baseline = build_finance_baseline_snapshot(
        {
            "source": "database",
            "scenario": None,
            # 06_ORDERS ORD-007
            "orders": [
                {
                    "order_id": "ORD-007",
                    "contract_id": "CON-005",
                    "service_id": "SVC-005",
                    "status": "Planned",
                    "order_date": "2026-07-01",
                    "due_date": "2026-09-15",
                    "order_revenue": 800_000_000,
                    "estimated_cost": 568_000_000,
                }
            ],
            # 04_CONTRACTS CON-005
            "contracts": [
                {
                    "contract_id": "CON-005",
                    "contract_value": 1_850_000_000,
                    "start_date": "2026-06-08",
                    "end_date": "2026-12-31",
                    "status": "Negotiation",
                    "payment_terms": "Possible LC/trade finance",
                }
            ],
            # 07_INVOICES INV-006
            "invoices": [
                {
                    "invoice_id": "INV-006",
                    "order_id": "ORD-007",
                    "issue_date": "2026-09-15",
                    "due_date": "2026-10-15",
                    "status": "Not issued",
                    "invoice_amount": 800_000_000,
                    "paid_date": None,
                }
            ],
            # 09_CASHFLOW
            "cashflow": [
                _cashflow(
                    "2026-06",
                    428_000_000,
                    610_000_000,
                    420_000_000,
                    122_000_000,
                    -160_000_000,
                ),
                _cashflow(
                    "2026-07",
                    390_000_000,
                    1_030_000_000,
                    710_000_000,
                    180_000_000,
                    -130_000_000,
                ),
                _cashflow(
                    "2026-08",
                    260_000_000,
                    720_000_000,
                    530_000_000,
                    165_000_000,
                    -155_000_000,
                ),
                _cashflow(
                    "2026-09",
                    1_600_000_000,
                    880_000_000,
                    630_000_000,
                    190_000_000,
                    350_000_000,
                ),
                _cashflow(
                    "2026-10",
                    800_000_000,
                    640_000_000,
                    490_000_000,
                    160_000_000,
                    150_000_000,
                ),
                _cashflow(
                    "2026-11",
                    1_500_000_000,
                    1_200_000_000,
                    880_000_000,
                    220_000_000,
                    300_000_000,
                ),
            ],
            "profile": {"target_gross_margin": 0.29},
        },
        invoice_reference_date="2026-08-31",
    )
    finance_item = finance["response"]["packs"][0]
    return PipelineContextRecord(
        session_id=BASELINE_SESSION_ID,
        finance_pack=FinanceBatchPack(
            contract_ids=["CON-005"],
            packs=[
                FinanceFeaturePack(
                    case_id="CASE-CON-005",
                    contract_id="CON-005",
                    company_id="OPC-001",
                    generated_at=datetime.now(UTC),
                    contract_name=finance_item["contract_name"],
                    source_record_ids=["CON-005", "ORD-007"],
                    handoff_summary="Finance baseline for CON-005.",
                    finance_details=finance_item["finance_details"],
                )
            ],
            portfolio_analysis=finance["response"]["portfolio_analysis"],
            baseline_inputs=baseline["baseline_inputs"],
            baseline_metadata=baseline["baseline_metadata"],
        ),
        risk_pack=RiskBatchPack.model_validate(
            {
                "contract_ids": ["CON-005"],
                "packs": [
                    {
                        "case_id": "CASE-CON-005",
                        "contract_id": "CON-005",
                        "generated_at": datetime.now(UTC),
                        "overall_risk_level": None,
                        "review_priority": "LOW",
                        "rule_evaluations": [],
                        "triggered_rule_ids": [],
                        "handoff_summary": "No governed risk rule triggered.",
                    }
                ],
            }
        ),
        decision_pack=DecisionBatchOutput(
            decisions=[
                DecisionCardOutput(
                    contract_id="CON-005",
                    accept_opportunity=False,
                    recommended_option="APPROVE_WITH_CONDITION",
                    protective_condition="Supplier confirmation required.",
                    capital_need=None,
                    risk_level=None,
                    review_priority="LOW",
                    decision_status="review",
                    reasons=[
                        "Finance baseline is available.",
                        "No governed risk rule was triggered.",
                        "Supplier confirmation remains required.",
                    ],
                )
            ]
        ),
    )


def _planner_baseline() -> PlannerContractBaseline:
    return PlannerContractBaseline(
        contract_id="CON-005",
        description="Trade documentation and reporting workflow",
        customer_id="CUS-008",
        start_date="2026-06-08",
        end_date="2026-12-31",
        status="Negotiation",
        contract_value=1_850_000_000,
        gross_margin=0.29,
        payment_terms="Possible LC/trade finance",
        orders=[
            PlannerOrderBaseline(
                order_id="ORD-007",
                due_date="2026-09-15",
                status="Planned",
                order_revenue=800_000_000,
                estimated_cost=568_000_000,
            )
        ],
        invoices=[
            PlannerInvoiceBaseline(
                invoice_id="INV-006",
                order_id="ORD-007",
                due_date="2026-10-15",
                status="Not issued",
                invoice_amount=800_000_000,
                paid_date=None,
            )
        ],
        funding_requests=[
            PlannerFundingBaseline(
                credit_case_id="CR-003",
                request_type="Trade finance/LC support",
                requested_amount=650_000_000,
                tenor="4 months",
                collateral_or_basis="CON-005 documentation",
                approval_status="Review",
            )
        ],
    )


def _draft(*changes: CrisisChange) -> CrisisDraft:
    now = datetime.now(UTC)
    return CrisisDraft(
        output=CrisisPlannerOutput(
            draft_id="draft-sheet17",
            contract_id="CON-005",
            status="CONFIRMED",
            assistant_message="Đã xác nhận mapping Crisis Card.",
            changes=list(changes),
            missing_fields=[],
            requires_confirmation=False,
        ),
        baseline=_planner_baseline(),
        version=1,
        created_at=now,
        updated_at=now,
    )


def _deadline_change(change_id: str = "change-1", scope: str = "CONTRACT"):
    return CrisisChange(
        change_id=change_id,
        category="deadline",
        operation="DELAY_BY",
        value=10,
        unit="DAYS",
        scope=scope,
        source_text="+10 days",
        confidence=0.98,
    )


def _cost_change(change_id: str = "change-2"):
    return CrisisChange(
        change_id=change_id,
        category="cost",
        operation="INCREASE_BY",
        value=15,
        unit="PERCENT",
        scope="REMAINING_ORDERS",
        source_text="+15% implementation cost",
        confidence=0.98,
    )


def _payment_change(change_id: str = "change-3"):
    return CrisisChange(
        change_id=change_id,
        category="payment",
        operation="DELAY_BY",
        value=30,
        unit="DAYS",
        scope="UNPAID_INVOICES",
        source_text="Payment delayed 30 days",
        confidence=0.98,
    )


def _condition_change(
    change_id: str = "change-4",
    *,
    target_record_ids: list[str] | None = None,
):
    return CrisisChange(
        change_id=change_id,
        category="finance_condition",
        operation="INCREASE_BY",
        value=5,
        unit="PERCENTAGE_POINTS",
        scope="BANK_PRODUCT",
        target_record_ids=target_record_ids or [],
        target_field="collateral_ratio",
        source_text="Collateral ratio +5 percentage points",
        confidence=0.98,
    )


def _request(draft: CrisisDraft, record: PipelineContextRecord):
    return build_planner_crisis_request(
        draft,
        baseline_session_id=BASELINE_SESSION_ID,
        baseline_hash=record.finance_pack.baseline_metadata[
            "source_snapshot_hash"
        ],
        graph_id=GRAPH_ID,
        scenario_id="CRISIS-SHEET17",
        finance_pack=record.finance_pack,
    )


def _run(
    request: CrisisBatchScenarioCreateRequest,
    record: PipelineContextRecord,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        crisis_scenario_service,
        "load_bank_product_catalog",
        lambda: deepcopy(BANK_PRODUCTS),
    )
    monkeypatch.setattr(
        crisis_scenario_service,
        "load_contract_credit_profiles",
        lambda contract_ids: {
            "CON-005": deepcopy(CREDIT_PROFILES[0]),
        },
    )
    return crisis_scenario_service.create_crisis_batch_scenario(
        request,
        context_record=record,
        persist=False,
    )


def _rows(envelope, section: str) -> list[dict]:
    return envelope.finance_pack.baseline_inputs[section]


def test_deadline_change_moves_the_contract_end_date_only() -> None:
    record = _context_record()
    request = _request(_draft(_deadline_change()), record)

    assert [change.target_key for change in request.changes] == [
        "contract:CON-005:end_date"
    ]
    envelope = crisis_scenario_service.create_crisis_batch_scenario(
        request,
        context_record=record,
        persist=False,
    )

    contracts = _rows(envelope, "contracts")
    assert contracts[0]["end_date"] == "2027-01-10"
    # The commitment moved; no cash movement was rebooked.
    assert envelope.finance_result.deltas.cashflow == []
    assert envelope.finance_result.deltas.funding_need == 0
    assert _rows(envelope, "orders")[0]["due_date"] == "2026-09-15"


def test_deadline_change_moves_open_order_due_dates() -> None:
    record = _context_record()
    request = _request(
        _draft(_deadline_change(scope="REMAINING_ORDERS")),
        record,
    )

    # 07_INVOICES bills an order after it is delivered, so a later delivery bills
    # later. The receipt move is derived from the order_id link, not asked for by
    # the card, and it only applies to an invoice still marked "Not issued".
    assert [change.target_key for change in request.changes] == [
        "order:ORD-007:due_date",
        "invoice:INV-006:due_date",
    ]
    assert {change.planner_change_id for change in request.changes} == {"change-1"}
    envelope = crisis_scenario_service.create_crisis_batch_scenario(
        request,
        context_record=record,
        persist=False,
    )

    assert _rows(envelope, "orders")[0]["due_date"] == "2026-09-25"
    assert _rows(envelope, "contracts")[0]["end_date"] == "2026-12-31"
    invoice = next(
        row for row in _rows(envelope, "invoices") if row["invoice_id"] == "INV-006"
    )
    # Baseline gap between delivery and receipt is preserved, not reset.
    assert invoice["due_date"] == "2026-10-25"


def test_cost_change_raises_estimated_cost_by_fifteen_percent() -> None:
    record = _context_record()
    envelope = crisis_scenario_service.create_crisis_batch_scenario(
        _request(_draft(_cost_change()), record),
        context_record=record,
        persist=False,
    )

    assert _rows(envelope, "orders")[0]["estimated_cost"] == 653_200_000
    assert "margin_analysis" in envelope.calculators_run
    assert envelope.finance_result.deltas.funding_need > 0


def test_payment_change_delays_the_invoice_into_the_next_month() -> None:
    record = _context_record()
    envelope = crisis_scenario_service.create_crisis_batch_scenario(
        _request(_draft(_payment_change()), record),
        context_record=record,
        persist=False,
    )

    assert _rows(envelope, "invoices")[0]["due_date"] == "2026-11-14"
    moved = {
        detail.month: detail.expected_cash_in_delta
        for detail in envelope.finance_result.deltas.cashflow_income
        if detail.expected_cash_in_delta
    }
    assert moved == {"2026-10": -800_000_000, "2026-11": 800_000_000}


def test_finance_condition_change_moves_one_named_bank_product() -> None:
    record = _context_record()
    envelope = _run(
        _request(
            _draft(_condition_change(target_record_ids=["BANKPROD-003"])),
            record,
        ),
        record,
        pytest.MonkeyPatch(),
    )

    products = {
        row["bank_product_id"]: row for row in _rows(envelope, "bank_products")
    }
    assert products["BANKPROD-003"]["collateral_ratio"] == 0.3
    # Untargeted rows keep the published catalog value.
    assert products["BANKPROD-002"]["collateral_ratio"] == 0.2
    assert [
        (outcome.record_id, outcome.before_value, outcome.after_value)
        for outcome in envelope.condition_outcomes
    ] == [("BANKPROD-003", 0.25, 0.3)]


def test_finance_condition_change_without_ids_moves_every_product() -> None:
    record = _context_record()
    envelope = _run(
        _request(_draft(_condition_change()), record),
        record,
        pytest.MonkeyPatch(),
    )

    ratios = {
        row["bank_product_id"]: row["collateral_ratio"]
        for row in _rows(envelope, "bank_products")
    }
    assert ratios == {
        "BANKPROD-002": 0.25,
        "BANKPROD-003": 0.3,
        "BANKPROD-004": 0.2,
    }


def test_credit_profile_condition_change_moves_the_requested_amount() -> None:
    record = _context_record()
    change = CrisisChange(
        change_id="change-1",
        category="finance_condition",
        operation="INCREASE_BY",
        value=10,
        unit="PERCENT",
        scope="CREDIT_PROFILE",
        target_field="requested_amount",
        source_text="Hạn mức đề nghị tăng 10%",
        confidence=0.95,
    )
    envelope = _run(
        _request(_draft(change), record),
        record,
        pytest.MonkeyPatch(),
    )

    profile = _rows(envelope, "credit_profiles")[0]
    assert profile["credit_case_id"] == "CR-003"
    assert profile["requested_amount"] == 715_000_000


def test_whole_crisis_card_runs_as_one_scenario() -> None:
    record = _context_record()
    request = _request(
        _draft(
            _deadline_change(),
            _cost_change(),
            _payment_change(),
            _condition_change(target_record_ids=["BANKPROD-003"]),
        ),
        record,
    )

    assert {change.crisis_field.value for change in request.changes} == {
        "deadline_change",
        "cost_change",
        "payment_change",
    }
    assert len(request.condition_changes) == 1

    envelope = _run(request, record, pytest.MonkeyPatch())

    assert envelope.status == "COMPLETE"
    assert _rows(envelope, "contracts")[0]["end_date"] == "2027-01-10"
    assert _rows(envelope, "orders")[0]["estimated_cost"] == 653_200_000
    assert _rows(envelope, "invoices")[0]["due_date"] == "2026-11-14"
    assert [
        row["collateral_ratio"]
        for row in _rows(envelope, "bank_products")
        if row["bank_product_id"] == "BANKPROD-003"
    ] == [0.3]
    assert set(envelope.calculators_run) >= {
        "margin_analysis",
        "liquidity_funding",
    }


def test_contract_scope_payment_delay_moves_every_open_invoice() -> None:
    # The model routinely answers "thanh toán chậm 30 ngày" with CONTRACT scope.
    record = _context_record()
    change = _payment_change()
    envelope = crisis_scenario_service.create_crisis_batch_scenario(
        _request(
            _draft(change.model_copy(update={"scope": "CONTRACT"})),
            record,
        ),
        context_record=record,
        persist=False,
    )

    assert _rows(envelope, "invoices")[0]["due_date"] == "2026-11-14"


def test_graph_exposes_a_seed_for_every_delivery_date() -> None:
    record = _context_record()
    graph = parse_calculation_graph_from_context(record)

    keys = {node.canonical_key for node in graph.nodes}
    assert "contract:CON-005:end_date" in keys
    assert "order:ORD-007:due_date" in keys

    impact = get_impacted_nodes_from_pack(graph, "order:ORD-007:due_date")
    reached = {node["canonical_key"] for node in impact["impacted_nodes"]}
    # Sheet 17 routes deadline_change to Risk & Compliance, and the closure ends
    # at the decision it informs.
    assert "decision" in reached
    # It also reaches the receipt. 07_INVOICES bills ORD-007 through INV-006 by
    # order_id, and 09_CASHFLOW's October cash-in equals that invoice exactly, so
    # delivering later bills later and the liquidity has to be recomputed. A
    # graph that stopped at the rules would contradict the engine's own numbers.
    assert "invoice:INV-006:due_date" in reached
    assert "cashflow:2026-10:expected_cash_in" in reached
    assert "funding_need" in reached
    assert impact["required_calculators"] == ["liquidity_funding"]


def test_scenario_orders_replace_the_rows_risk_scores() -> None:
    scenario_orders = [
        {
            "order_id": "ORD-007",
            "contract_id": "CON-005",
            "customer_id": "CUS-008",
            "service_id": "SVC-005",
            "status": "Planned",
            "order_date": "2026-07-01",
            "due_date": "2026-09-25",
            "order_revenue": 800_000_000,
            "estimated_cost": 653_200_000,
        },
        {
            "order_id": "ORD-001",
            "contract_id": "CON-001",
            "customer_id": "CUS-001",
            "service_id": "SVC-002",
            "status": "Delivered",
            "order_date": "2026-05-20",
            "due_date": "2026-06-09",
            "order_revenue": 45_000_000,
            "estimated_cost": 14_000_000,
        },
    ]

    with activate_scenario_overrides(orders=scenario_orders):
        orders = get_contract_orders_impl("CON-005")

    assert [order.order_id for order in orders] == ["ORD-007"]
    assert orders[0].due_date == date(2026, 9, 25)
    assert orders[0].estimated_cost == Decimal("653200000")


def test_scenario_bank_products_replace_the_catalog_decision_reads() -> None:
    overridden = deepcopy(BANK_PRODUCTS)
    overridden[1]["collateral_ratio"] = 0.3

    with activate_scenario_overrides(bank_products=overridden):
        catalog = {
            row["bank_product_id"]: row["collateral_ratio"]
            for row in load_bank_product_catalog()
        }

    assert catalog["BANKPROD-003"] == 0.3
