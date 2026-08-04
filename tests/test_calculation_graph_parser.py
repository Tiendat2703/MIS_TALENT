from __future__ import annotations

import pytest

from app.schema.calculation_graph import (
    CalculationNodeType,
    CalculationRelationType,
)
from app.service.calculation_graph_parser import CalculationGraphParser
from app.service.calculation_graph_service import get_impacted_nodes_from_pack


def _baseline_logs():
    finance = {
        "session_id": 82,
        "stage": "finance",
        "response": {
            "contract_ids": ["CON-005"],
            "packs": [
                {
                    "contract_id": "CON-005",
                    "contract_name": "Digital deployment",
                    "company_id": "OPC-001",
                    "requested_amount": None,
                    "delivery_delay_days": None,
                    "finance_details": {
                        "contract_economics": {
                            "contract_value": 1_850_000_000,
                            "expected_gross_margin_rate": 0.29,
                            "expected_gross_margin_amount": 536_500_000,
                        },
                        "order_allocation": {
                            "allocated_order_revenue": 800_000_000,
                            "allocated_order_cost": 568_000_000,
                            "allocated_order_margin_amount": 232_000_000,
                            "allocated_order_margin_rate": 0.29,
                            "allocated_order_ratio": 0.4324,
                            "unallocated_contract_value": 1_050_000_000,
                        },
                        "portfolio_context": {
                            "projected_closing_cash": -160_000_000,
                            "cash_reserve_minimum": 550_000_000,
                            "reserve_gap": 710_000_000,
                            "maximum_reserve_gap": 710_000_000,
                            "funding_need": 710_000_000,
                            "months_below_reserve": ["2026-06", "2026-07"],
                            "negative_cash_months": ["2026-06"],
                        },
                        "funding_need": {
                            "type": None,
                            "source": "decision_required",
                            "requested_amount_status": "MISSING",
                            "requested_amount_source": "missing",
                        },
                        "contract_status": "Negotiation",
                        "contract_lifecycle": "NEGOTIATION",
                        "payment_terms": "Possible LC/trade finance",
                    },
                }
            ],
            "portfolio_analysis": {
                "margin_analysis": {
                    "by_order": [
                        {
                            "order_id": "ORD-007",
                            "contract_id": "CON-005",
                            "revenue": 800_000_000,
                            "estimated_cost": 568_000_000,
                        }
                    ]
                },
                "invoice_classification": {
                    "buckets": {
                        "paid": [],
                        "overdue": [],
                        "open_current": [],
                        "not_issued": [
                            {
                                "invoice_id": "INV-006",
                                "order_id": "ORD-007",
                                "amount": 800_000_000,
                                "status": "Not issued",
                            }
                        ],
                    }
                },
            },
        },
    }
    risk = {
        "session_id": 82,
        "stage": "risk",
        "response": {
            "contract_ids": ["CON-005"],
            "packs": [
                {
                    "contract_id": "CON-005",
                    "rule_evaluations": [
                        {
                            "rule_id": "RR-001",
                            "scope": "CONTRACT",
                            "status": "NOT_APPLICABLE",
                            "severity": "CRITICAL",
                            "evidence_sources": ["13_RISK_RULES"],
                            "evidence_paths": ["13_RISK_RULES.trigger_condition"],
                            "message": (
                                "No linked transaction exists for this contract."
                            ),
                        },
                        {
                            "rule_id": "RR-002",
                            "scope": "PORTFOLIO",
                            "status": "TRIGGERED",
                            "severity": "HIGH",
                            "evidence_paths": [
                                "finance_details.portfolio_context.projected_closing_cash",
                                "finance_details.portfolio_context.cash_reserve_minimum",
                            ],
                            "observed_metrics": [
                                {"metric": "maximum_reserve_gap", "value": 710_000_000}
                            ],
                        },
                        {
                            "rule_id": "RR-003",
                            "scope": "CONTRACT",
                            "status": "NOT_TRIGGERED",
                            "severity": None,
                            "evidence_paths": [
                                "finance_details.contract_economics.expected_gross_margin_rate"
                            ],
                            "observed_metrics": [
                                {
                                    "metric": "expected_gross_margin_rate",
                                    "value": "[CONFIDENTIAL_VALUE]",
                                }
                            ],
                            "comparison_operator": "<",
                            "comparison_value": "0.28",
                            "message": (
                                "The governed evidence does not satisfy the "
                                "rule condition."
                            ),
                        },
                        {
                            "rule_id": "RR-007",
                            "scope": "CONTRACT",
                            "status": "NOT_TRIGGERED",
                            "severity": "HIGH",
                            "observed_value": "0",
                            "evidence_sources": ["06_ORDERS"],
                            "evidence_paths": [
                                "06_ORDERS.due_date",
                                "06_ORDERS.status",
                            ],
                            "evidence_scope": "MAX_OPEN_ORDER_DELAY",
                            "comparison_operator": ">",
                            "comparison_value": "7.0",
                            "message": (
                                "No unfinished order was overdue as of "
                                "2026-07-29."
                            ),
                        },
                    ],
                }
            ],
        },
    }
    decision = {
        "session_id": 82,
        "stage": "decision",
        "response": {
            "decisions": [
                {
                    "contract_id": "CON-005",
                    "recommended_option": "APPROVE_WITH_CONDITION",
                    "decision_status": "review",
                    "capital_need": 650_000_000,
                    "risk_level": None,
                    "review_priority": "CRITICAL",
                    "protective_condition": "Founder confirmation required.",
                    "funding_need_type": "TRADE_FINANCE",
                    "selected_bank_product_id": "BANKPROD-003",
                    "selected_bank_product_name": "Trade finance/LC workflow",
                    "bank_precheck_status": "ELIGIBLE_AWAITING_APPROVAL",
                }
            ]
        },
    }
    return finance, risk, decision


def test_parser_builds_contract_metric_risk_decision_graph() -> None:
    finance, risk, decision = _baseline_logs()

    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    assert pack.graph_id == "CALC-RUN-82"
    assert pack.baseline_session_id == 82
    assert any(
        node.node_type is CalculationNodeType.CONTRACT
        and node.scope_id == "CON-005"
        for node in pack.nodes
    )
    assert any(
        node.node_type is CalculationNodeType.METRIC
        and node.canonical_key == "allocated_order_cost"
        and node.value_json == 568_000_000
        for node in pack.nodes
    )
    assert any(
        edge.relation_type is CalculationRelationType.EVALUATED_BY
        and "expected_gross_margin_rate" in edge.from_node_id
        and "RR-003" in edge.to_node_id
        for edge in pack.edges
    )
    assert not any(
        edge.relation_type is CalculationRelationType.INFORMS
        and "RR-002" in edge.from_node_id
        and edge.to_node_id.endswith(":decision")
        for edge in pack.edges
    )
    assert any(
        edge.relation_type is CalculationRelationType.INFORMS
        and "RR-003" in edge.from_node_id
        and edge.to_node_id.endswith(":decision")
        for edge in pack.edges
    )


def test_parser_retains_risk_reason_and_builds_derived_evidence() -> None:
    finance, risk, decision = _baseline_logs()

    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    rr_007 = next(
        node
        for node in pack.nodes
        if node.node_type is CalculationNodeType.RISK_RULE
        and node.canonical_key == "RR-007"
    )
    assert rr_007.value_json["observed_value"] == "0"
    assert rr_007.value_json["message"].startswith("No unfinished order")

    delay_metric = next(
        node
        for node in pack.nodes
        if node.node_type is CalculationNodeType.METRIC
        and node.canonical_key == "max_open_order_delay"
    )
    assert delay_metric.display_name == "Maximum Open Order Delay"
    assert delay_metric.value_json == "0"
    assert delay_metric.unit == "DAYS"
    assert any(
        edge.relation_type is CalculationRelationType.EVALUATED_BY
        and edge.from_node_id == delay_metric.node_id
        and edge.to_node_id == rr_007.node_id
        for edge in pack.edges
    )

    applicability_reason = next(
        node
        for node in pack.nodes
        if node.node_type is CalculationNodeType.EVIDENCE
        and node.canonical_key == "rr-001_applicability_reason"
    )
    assert applicability_reason.value_json["reason"].startswith(
        "No linked transaction"
    )
    assert any(
        edge.relation_type is CalculationRelationType.EXPLAINS
        and edge.from_node_id == applicability_reason.node_id
        for edge in pack.edges
    )


def test_parser_adds_contract_team_inputs_and_bank_product_lineage() -> None:
    finance, risk, decision = _baseline_logs()

    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    team_inputs = {
        node.canonical_key: node
        for node in pack.nodes
        if node.node_type is CalculationNodeType.INPUT
    }
    assert set(team_inputs) == {
        "invoice_inputs",
        "funding_need_status",
        "contract_status_lifecycle",
        "order:ORD-007:estimated_cost",
        "payment_terms",
    }
    assert team_inputs["invoice_inputs"].value_json["invoice_count"] == 1
    assert (
        team_inputs["invoice_inputs"].value_json["not_issued_invoice_total"]
        == 800_000_000
    )
    assert (
        team_inputs["funding_need_status"].value_json[
            "requested_amount_status"
        ]
        == "MISSING"
    )

    bank_product = next(
        node
        for node in pack.nodes
        if node.node_type is CalculationNodeType.BANK_PRODUCT
    )
    assert bank_product.canonical_key == "BANKPROD-003"
    assert any(
        edge.relation_type is CalculationRelationType.MATCHES_PRODUCT
        and edge.from_node_id == team_inputs["payment_terms"].node_id
        and edge.to_node_id == bank_product.node_id
        for edge in pack.edges
    )
    assert any(
        edge.relation_type is CalculationRelationType.INFORMS
        and edge.from_node_id == bank_product.node_id
        and edge.to_node_id.endswith(":decision")
        for edge in pack.edges
    )


def test_contract_payment_terms_baseline_is_exact_impact_seed() -> None:
    finance, risk, decision = _baseline_logs()
    payment_terms = "30% advance, 70% acceptance"
    finance["baseline_inputs"] = {
        "contracts": [
            {
                "contract_id": "CON-005",
                "payment_terms": payment_terms,
            }
        ]
    }
    finance["response"]["packs"][0]["requested_amount"] = 555_000_000
    finance["response"]["packs"][0]["finance_details"][
        "payment_terms"
    ] = payment_terms
    finance["response"]["packs"][0]["finance_details"]["funding_need"][
        "requested_amount_status"
    ] = "CALCULATED"

    pack = CalculationGraphParser().parse(82, finance, risk, decision)
    contract_terms = next(
        node
        for node in pack.nodes
        if node.canonical_key == "contract:CON-005:payment_terms"
    )
    legacy_terms = next(
        node
        for node in pack.nodes
        if node.canonical_key == "payment_terms"
    )
    funding_status = next(
        node
        for node in pack.nodes
        if node.canonical_key == "funding_need_status"
    )
    requested_amount = next(
        node
        for node in pack.nodes
        if node.canonical_key == "requested_amount"
    )
    bank_product = next(
        node
        for node in pack.nodes
        if node.node_type is CalculationNodeType.BANK_PRODUCT
    )

    assert contract_terms.scope_id == "CON-005"
    assert contract_terms.contract_id == "CON-005"
    assert contract_terms.value_json == payment_terms
    assert contract_terms.unit == "TEXT"
    assert contract_terms.source_json_path == (
        "$.baseline_inputs.contracts[0].payment_terms"
    )
    assert any(
        edge.relation_type is CalculationRelationType.INPUT_TO
        and edge.from_node_id == contract_terms.node_id
        and edge.to_node_id == legacy_terms.node_id
        and edge.formula_id == "PAYMENT_TERMS_HANDOFF"
        for edge in pack.edges
    )
    assert {
        edge.to_node_id
        for edge in pack.edges
        if edge.relation_type is CalculationRelationType.INPUT_TO
        and edge.from_node_id == legacy_terms.node_id
        and edge.formula_id == "RESOLVE_FUNDING_TERM_AMOUNT"
    } == {
        funding_status.node_id,
        requested_amount.node_id,
    }
    assert any(
        edge.relation_type is CalculationRelationType.MATCHES_PRODUCT
        and edge.from_node_id == legacy_terms.node_id
        and edge.to_node_id == bank_product.node_id
        for edge in pack.edges
    )

    impact = get_impacted_nodes_from_pack(
        pack,
        "contract:CON-005:payment_terms",
        scope_id="CON-005",
    )
    depth_by_key = {
        item["canonical_key"]: item["depth"]
        for item in impact["impacted_nodes"]
    }
    assert depth_by_key["payment_terms"] == 1
    assert depth_by_key["funding_need_status"] == 2
    assert depth_by_key["requested_amount"] == 2
    assert depth_by_key["BANKPROD-003"] == 2
    assert depth_by_key["decision"] == 3
    assert not any(key.startswith("cashflow:") for key in depth_by_key)
    assert impact["required_calculators"] == ["payment_terms_mapping"]


def test_contract_payment_terms_seed_works_without_legacy_response_node() -> None:
    finance, risk, decision = _baseline_logs()
    finance["baseline_inputs"] = {
        "contracts": [
            {
                "contract_id": "CON-005",
                "payment_terms": "30% advance, 70% acceptance",
            }
        ]
    }
    del finance["response"]["packs"][0]["finance_details"]["payment_terms"]

    pack = CalculationGraphParser().parse(82, finance, risk, decision)
    contract_terms = next(
        node
        for node in pack.nodes
        if node.canonical_key == "contract:CON-005:payment_terms"
    )
    bank_product = next(
        node
        for node in pack.nodes
        if node.node_type is CalculationNodeType.BANK_PRODUCT
    )

    assert not any(
        node.canonical_key == "payment_terms" for node in pack.nodes
    )
    assert any(
        edge.relation_type is CalculationRelationType.MATCHES_PRODUCT
        and edge.from_node_id == contract_terms.node_id
        and edge.to_node_id == bank_product.node_id
        for edge in pack.edges
    )


def test_formula_registry_binds_required_metric_inputs() -> None:
    finance, risk, decision = _baseline_logs()

    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    margin_edges = [
        edge
        for edge in pack.edges
        if edge.relation_type is CalculationRelationType.INPUT_TO
        and edge.formula_id == "ALLOCATED_MARGIN_RATE"
    ]
    assert {
        edge.from_node_id.rsplit(":", 1)[-1] for edge in margin_edges
    } == {"allocated_order_revenue", "allocated_order_cost"}


def test_order_estimated_cost_reaches_allocated_cost_and_margin_metrics() -> None:
    finance, risk, decision = _baseline_logs()

    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    by_key = {node.canonical_key: node for node in pack.nodes}
    estimated_cost = by_key["order:ORD-007:estimated_cost"]
    allocated_cost = by_key["allocated_order_cost"]
    margin_amount = by_key["allocated_order_margin_amount"]
    margin_rate = by_key["allocated_order_margin_rate"]

    assert estimated_cost.node_type is CalculationNodeType.INPUT
    assert estimated_cost.value_json == 568_000_000
    assert estimated_cost.unit == "VND"
    assert estimated_cost.source_json_path.endswith(
        ".by_order[0].estimated_cost"
    )
    assert any(
        edge.relation_type is CalculationRelationType.INPUT_TO
        and edge.from_node_id == estimated_cost.node_id
        and edge.to_node_id == allocated_cost.node_id
        and edge.formula_id == "SUM_ORDER_ESTIMATED_COST"
        for edge in pack.edges
    )
    assert any(
        edge.relation_type is CalculationRelationType.INPUT_TO
        and edge.from_node_id == allocated_cost.node_id
        and edge.to_node_id == margin_amount.node_id
        for edge in pack.edges
    )
    assert any(
        edge.relation_type is CalculationRelationType.INPUT_TO
        and edge.from_node_id == allocated_cost.node_id
        and edge.to_node_id == margin_rate.node_id
        for edge in pack.edges
    )


def test_order_estimated_cost_accepts_legacy_finance_log_alias() -> None:
    finance, risk, decision = _baseline_logs()
    order = finance["response"]["portfolio_analysis"]["margin_analysis"]["by_order"][0]
    order["cost"] = order.pop("estimated_cost")

    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    estimated_cost = next(
        node
        for node in pack.nodes
        if node.canonical_key == "order:ORD-007:estimated_cost"
    )
    assert estimated_cost.value_json == 568_000_000
    assert estimated_cost.source_json_path.endswith(".by_order[0].cost")


def test_cashflow_direct_cost_reaches_liquidity_and_funding_by_depth() -> None:
    finance, risk, decision = _baseline_logs()
    finance["baseline_inputs"] = {
        "orders": [],
        "cashflow": [
            {
                "month": "2026-06",
                "expected_cash_in": 428_000_000,
                "expected_cash_out": 610_000_000,
                "direct_cost": 420_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": -160_000_000,
            },
            {
                "month": "2026-07",
                "expected_cash_in": 690_000_000,
                "expected_cash_out": 530_000_000,
                "direct_cost": 360_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 0,
            },
        ],
        "profile": {"target_gross_margin": 0.28},
    }
    finance["response"]["portfolio_analysis"]["liquidity_brief"] = {
        "by_month": [
            {
                "month": "2026-06",
                "projected_closing_cash": -160_000_000,
                "cash_reserve_minimum": 550_000_000,
                "reserve_gap": 710_000_000,
                "net_operating_flow": -182_000_000,
            },
            {
                "month": "2026-07",
                "projected_closing_cash": 0,
                "cash_reserve_minimum": 550_000_000,
                "reserve_gap": 550_000_000,
                "net_operating_flow": 160_000_000,
            },
        ],
        "funding_need": 710_000_000,
    }

    pack = CalculationGraphParser().parse(82, finance, risk, decision)
    by_key = {node.canonical_key: node for node in pack.nodes}

    direct_cost = by_key["cashflow:2026-06:direct_cost"]
    assert direct_cost.node_type is CalculationNodeType.INPUT
    assert direct_cost.value_json == 420_000_000
    assert direct_cost.unit == "VND"
    assert direct_cost.scope_id == "OPC-001"
    assert direct_cost.owner_agent == "FINANCE"
    assert direct_cost.calculator == "liquidity_funding"
    assert direct_cost.source_json_path == (
        "$.baseline_inputs.cashflow[0].direct_cost"
    )
    assert (
        by_key["cashflow:2026-06:reserve_gap"].value_json
        == 710_000_000
    )

    result = get_impacted_nodes_from_pack(
        pack,
        "cashflow:2026-06:direct_cost",
        scope_id="OPC-001",
    )
    depth_by_key = {
        item["canonical_key"]: item["depth"]
        for item in result["impacted_nodes"]
    }
    assert depth_by_key["cashflow:2026-06:expected_cash_out"] == 1
    assert depth_by_key["cashflow:2026-06:projected_closing_cash"] == 2
    assert depth_by_key["cashflow:2026-06:reserve_gap"] == 3
    assert depth_by_key["funding_need"] == 4
    # Closing balance deltas persist into later forecast months.
    assert depth_by_key["cashflow:2026-07:projected_closing_cash"] == 2
    assert depth_by_key["cashflow:2026-07:reserve_gap"] == 3
    assert result["required_calculators"] == ["liquidity_funding"]


def test_invoice_due_date_reaches_expected_cash_in_and_liquidity() -> None:
    finance, risk, decision = _baseline_logs()
    finance["baseline_inputs"] = {
        "orders": [{
            "order_id": "ORD-007",
            "contract_id": "CON-005",
            "order_date": "2026-08-01",
            "due_date": "2026-10-31",
            "estimated_cost": 568_000_000,
        }],
        "invoices": [{
            "invoice_id": "INV-007",
            "order_id": "ORD-007",
            "issue_date": "2026-08-15",
            "due_date": "2026-09-15",
            "status": "Open",
            "invoice_amount": 150_000_000,
            "paid_date": None,
        }],
        "cashflow": [
            {
                "month": "2026-09",
                "expected_cash_in": 500_000_000,
                "expected_cash_out": 300_000_000,
                "direct_cost": 150_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 250_000_000,
            },
            {
                "month": "2026-10",
                "expected_cash_in": 450_000_000,
                "expected_cash_out": 280_000_000,
                "direct_cost": 140_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": 300_000_000,
            },
        ],
        "profile": {"target_gross_margin": 0.28},
    }

    pack = CalculationGraphParser().parse(82, finance, risk, decision)
    by_key = {node.canonical_key: node for node in pack.nodes}

    invoice_due_date = by_key["invoice:INV-007:due_date"]
    assert invoice_due_date.node_type is CalculationNodeType.INPUT
    assert invoice_due_date.scope_id == "CON-005"
    assert invoice_due_date.value_json == "2026-09-15"
    assert invoice_due_date.unit == "DATE"
    assert invoice_due_date.source_json_path == (
        "$.baseline_inputs.invoices[0].due_date"
    )

    result = get_impacted_nodes_from_pack(
        pack,
        "invoice:INV-007:due_date",
        scope_id="CON-005",
    )
    depth_by_key = {
        item["canonical_key"]: item["depth"]
        for item in result["impacted_nodes"]
    }
    assert depth_by_key["cashflow:2026-09:expected_cash_in"] == 1
    assert depth_by_key["cashflow:2026-09:projected_closing_cash"] == 2
    assert depth_by_key["cashflow:2026-10:projected_closing_cash"] == 2
    assert depth_by_key["cashflow:2026-09:reserve_gap"] == 3
    assert depth_by_key["funding_need"] == 4
    assert result["required_calculators"] == ["liquidity_funding"]


def test_order_estimated_cost_connects_to_cashflow_allocation_window() -> None:
    finance, risk, decision = _baseline_logs()
    finance["baseline_inputs"] = {
        "orders": [
            {
                "order_id": "ORD-007",
                "contract_id": "CON-005",
                "order_date": "2026-06-10",
                "due_date": "2026-07-25",
                "estimated_cost": 568_000_000,
            }
        ],
        "cashflow": [
            {
                "month": month,
                "expected_cash_out": 610_000_000,
                "direct_cost": 420_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": -160_000_000,
            }
            for month in ("2026-05", "2026-06", "2026-07", "2026-08")
        ],
        "profile": {},
    }

    pack = CalculationGraphParser().parse(82, finance, risk, decision)
    allocation_edges = [
        edge
        for edge in pack.edges
        if edge.formula_id == "EVEN_ORDER_COST_ALLOCATION"
    ]

    assert {
        next(
            node.canonical_key
            for node in pack.nodes
            if node.node_id == edge.to_node_id
        )
        for edge in allocation_edges
    } == {
        "cashflow:2026-06:direct_cost",
        "cashflow:2026-07:direct_cost",
    }

    result = get_impacted_nodes_from_pack(
        pack,
        "order:ORD-007:estimated_cost",
        scope_id="CON-005",
    )
    depth_by_key = {
        item["canonical_key"]: item["depth"]
        for item in result["impacted_nodes"]
    }
    assert depth_by_key["cashflow:2026-06:direct_cost"] == 1
    assert depth_by_key["cashflow:2026-07:direct_cost"] == 1
    assert depth_by_key["cashflow:2026-06:expected_cash_out"] == 2
    assert depth_by_key["cashflow:2026-06:projected_closing_cash"] == 3
    assert depth_by_key["cashflow:2026-06:reserve_gap"] == 4
    assert depth_by_key["funding_need"] == 5
    assert set(result["required_calculators"]) == {
        "liquidity_funding",
        "margin_analysis",
    }


def test_cashflow_baseline_inside_response_remains_readable() -> None:
    finance, risk, decision = _baseline_logs()
    finance["response"]["baseline_inputs"] = {
        "cashflow": [
            {
                "month": "2026-06",
                "direct_cost": 420_000_000,
                "expected_cash_out": 610_000_000,
                "projected_closing_cash": -160_000_000,
            }
        ]
    }

    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    direct_cost = next(
        node
        for node in pack.nodes
        if node.canonical_key == "cashflow:2026-06:direct_cost"
    )
    assert direct_cost.source_json_path == (
        "$.response.baseline_inputs.cashflow[0].direct_cost"
    )


def test_parser_rejects_contract_mismatch_between_stage_logs() -> None:
    finance, risk, decision = _baseline_logs()
    risk["response"]["packs"][0]["contract_id"] = "CON-999"

    with pytest.raises(ValueError, match="Risk contracts do not match"):
        CalculationGraphParser().parse(82, finance, risk, decision)


def _delivery_baseline():
    """A contract with an end date, one order, and no cashflow to distract."""
    finance, risk, decision = _baseline_logs()
    finance["baseline_inputs"] = {
        "contracts": [{
            "contract_id": "CON-005",
            "end_date": "2027-03-31",
        }],
        "orders": [{
            "order_id": "ORD-007",
            "contract_id": "CON-005",
            "order_date": "2026-08-01",
            "due_date": "2026-10-31",
            "estimated_cost": 568_000_000,
        }],
        "profile": {"target_gross_margin": 0.28},
    }
    return finance, risk, decision


def test_a_moved_delivery_date_only_reaches_rules_scored_on_a_delivery_date():
    """RR-007 cites 06_ORDERS.due_date; the margin and transaction rules do not.

    Wiring the date to every contract rule made the impact trace claim an end-date
    shift drives them all, which turned the Analyze causal chain into a flat list
    of every rule in the workbook.
    """
    finance, risk, decision = _delivery_baseline()
    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    for seed in ("contract:CON-005:end_date", "order:ORD-007:due_date"):
        result = get_impacted_nodes_from_pack(pack, seed, scope_id="CON-005")
        rules = sorted(
            item["canonical_key"]
            for item in result["impacted_nodes"]
            if item["node_type"] == CalculationNodeType.RISK_RULE.value
        )
        assert rules == ["RR-007"], seed
        # The decision still hears about the move; only the rule fan-out narrowed.
        assert "decision" in {
            item["canonical_key"] for item in result["impacted_nodes"]
        }, seed


def test_narrowing_the_delivery_edges_cannot_change_which_calculators_run():
    """The recompute guard compares graph-required calculators against what ran.

    Rule nodes carry no calculator, so the fan-out never contributed one. This
    pins that, because a regression here would make a Crisis Card skip a
    calculator or fail the coverage check outright.
    """
    finance, risk, decision = _delivery_baseline()
    pack = CalculationGraphParser().parse(82, finance, risk, decision)

    for seed in ("contract:CON-005:end_date", "order:ORD-007:due_date"):
        result = get_impacted_nodes_from_pack(pack, seed, scope_id="CON-005")
        assert [
            item["canonical_key"]
            for item in result["impacted_nodes"]
            if item["node_type"] == CalculationNodeType.RISK_RULE.value
            and item.get("calculator")
        ] == [], seed


def test_delivery_edges_stay_complete_when_no_rule_declares_delivery_evidence():
    """A rule set that never cites a delivery date must not lose the chain.

    Dropping every edge would leave a deadline card with nothing downstream, which
    is worse than the noise it replaces, so the wiring falls back to all rules.
    """
    finance, risk, decision = _delivery_baseline()
    for evaluation in risk["response"]["packs"][0]["rule_evaluations"]:
        if evaluation["rule_id"] == "RR-007":
            evaluation["evidence_paths"] = ["13_RISK_RULES.trigger_condition"]
            evaluation.pop("evidence_scope", None)

    pack = CalculationGraphParser().parse(82, finance, risk, decision)
    result = get_impacted_nodes_from_pack(
        pack, "contract:CON-005:end_date", scope_id="CON-005"
    )
    rules = {
        item["canonical_key"]
        for item in result["impacted_nodes"]
        if item["node_type"] == CalculationNodeType.RISK_RULE.value
    }
    assert {"RR-001", "RR-003", "RR-007"} <= rules
