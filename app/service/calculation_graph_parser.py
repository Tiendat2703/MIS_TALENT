"""Parse compatible stage envelopes into one baseline calculation graph.

Production callers adapt the authoritative packs from ``public.context`` to
this long-lived parser API. Historical tests and tools may still pass agent-log
envelopes directly. Finance's optional immutable ``baseline_inputs`` snapshot
provides exact Crisis seeds such as monthly ``direct_cost``. Operational events
and free-form reasoning are intentionally ignored.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from app.schema.calculation_graph import (
    CalculationGraphEdge,
    CalculationGraphNode,
    CalculationGraphPack,
    CalculationNodeType,
    CalculationRelationType,
    CalculationScopeType,
)


@dataclass(frozen=True)
class MetricSpec:
    canonical_key: str
    path: tuple[str, ...]
    unit: str | None = None
    formula_id: str | None = None
    calculator: str | None = None


CONTRACT_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        "contract_value",
        ("finance_details", "contract_economics", "contract_value"),
        "VND",
    ),
    MetricSpec(
        "expected_gross_margin_rate",
        ("finance_details", "contract_economics", "expected_gross_margin_rate"),
        "RATIO",
    ),
    MetricSpec(
        "expected_gross_margin_amount",
        ("finance_details", "contract_economics", "expected_gross_margin_amount"),
        "VND",
        "EXPECTED_GROSS_MARGIN_AMOUNT",
    ),
    MetricSpec(
        "allocated_order_revenue",
        ("finance_details", "order_allocation", "allocated_order_revenue"),
        "VND",
        "SUM_ORDER_REVENUE",
    ),
    MetricSpec(
        "allocated_order_cost",
        ("finance_details", "order_allocation", "allocated_order_cost"),
        "VND",
        "SUM_ORDER_ESTIMATED_COST",
        "margin_analysis",
    ),
    MetricSpec(
        "allocated_order_margin_amount",
        ("finance_details", "order_allocation", "allocated_order_margin_amount"),
        "VND",
        "ALLOCATED_MARGIN_AMOUNT",
        "margin_analysis",
    ),
    MetricSpec(
        "allocated_order_margin_rate",
        ("finance_details", "order_allocation", "allocated_order_margin_rate"),
        "RATIO",
        "ALLOCATED_MARGIN_RATE",
        "margin_analysis",
    ),
    MetricSpec(
        "allocated_order_ratio",
        ("finance_details", "order_allocation", "allocated_order_ratio"),
        "RATIO",
        "ALLOCATED_ORDER_RATIO",
    ),
    MetricSpec(
        "unallocated_contract_value",
        ("finance_details", "order_allocation", "unallocated_contract_value"),
        "VND",
        "UNALLOCATED_CONTRACT_VALUE",
    ),
    MetricSpec("requested_amount", ("requested_amount",), "VND"),
    MetricSpec("delivery_delay_days", ("delivery_delay_days",), "DAYS"),
)


PORTFOLIO_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        "projected_closing_cash",
        ("finance_details", "portfolio_context", "projected_closing_cash"),
        "VND",
        None,
        "liquidity_funding",
    ),
    MetricSpec(
        "cash_reserve_minimum",
        ("finance_details", "portfolio_context", "cash_reserve_minimum"),
        "VND",
        None,
        "liquidity_funding",
    ),
    MetricSpec(
        "reserve_gap",
        ("finance_details", "portfolio_context", "reserve_gap"),
        "VND",
        "RESERVE_GAP",
        "liquidity_funding",
    ),
    MetricSpec(
        "maximum_reserve_gap",
        ("finance_details", "portfolio_context", "maximum_reserve_gap"),
        "VND",
        "MAXIMUM_RESERVE_GAP",
        "liquidity_funding",
    ),
    MetricSpec(
        "funding_need",
        ("finance_details", "portfolio_context", "funding_need"),
        "VND",
        "PORTFOLIO_FUNDING_NEED",
        "liquidity_funding",
    ),
    MetricSpec(
        "months_below_reserve",
        ("finance_details", "portfolio_context", "months_below_reserve"),
        "MONTH_LIST",
        None,
        "liquidity_funding",
    ),
    MetricSpec(
        "negative_cash_months",
        ("finance_details", "portfolio_context", "negative_cash_months"),
        "MONTH_LIST",
        None,
        "liquidity_funding",
    ),
)


# Explicit calculation registry.  It contains dependency topology only; formula
# execution remains in Finance-owned deterministic tools.
FORMULA_INPUTS: dict[str, tuple[str, ...]] = {
    "EXPECTED_GROSS_MARGIN_AMOUNT": (
        "contract_value",
        "expected_gross_margin_rate",
    ),
    "ALLOCATED_MARGIN_AMOUNT": (
        "allocated_order_revenue",
        "allocated_order_cost",
    ),
    "ALLOCATED_MARGIN_RATE": (
        "allocated_order_revenue",
        "allocated_order_cost",
    ),
    "ALLOCATED_ORDER_RATIO": (
        "contract_value",
        "allocated_order_revenue",
    ),
    "UNALLOCATED_CONTRACT_VALUE": (
        "contract_value",
        "allocated_order_revenue",
    ),
    "RESERVE_GAP": (
        "projected_closing_cash",
        "cash_reserve_minimum",
    ),
    "MAXIMUM_RESERVE_GAP": ("reserve_gap",),
    "PORTFOLIO_FUNDING_NEED": ("maximum_reserve_gap",),
}


# Finance inputs that can change the management recommendation even when no risk
# rule is triggered.  These are conservative invalidation edges, not formulas.
DIRECT_DECISION_METRICS = {
    "contract_value",
    "expected_gross_margin_rate",
    "requested_amount",
    "delivery_delay_days",
    "funding_need",
}

DERIVED_RISK_METRICS: dict[str, tuple[str, str | None]] = {
    "max_open_order_delay": ("Maximum Open Order Delay", "DAYS"),
    "maximum_open_order_delay": ("Maximum Open Order Delay", "DAYS"),
}

# Evidence that marks a risk rule as one a moved delivery date can reach: the
# workbook columns holding a commitment date, the metrics derived from them, and
# the evidence scopes the Risk agent stamps when it resolves them. Matching on
# evidence keeps the wiring independent of which rule ids 13_RISK_RULES ships.
DELIVERY_DATE_EVIDENCE = {
    "due_date",
    "end_date",
    "delivery_delay_days",
    "late_delivery_penalty_exposure",
    "announced_delivery_slip",
    "on_time_delivery_assumption",
    "max_open_order_delay",
    "maximum_open_order_delay",
}


def _dig(value: Any, path: Iterable[str]) -> Any:
    current = value
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _response(log_payload: dict[str, Any], expected_stage: str) -> dict[str, Any]:
    if not isinstance(log_payload, dict):
        raise TypeError(f"{expected_stage} log must be an object")
    stage = log_payload.get("stage")
    if stage is not None and stage != expected_stage:
        raise ValueError(
            f"Expected {expected_stage} log but received stage={stage!r}"
        )
    response = log_payload.get("response", log_payload)
    if not isinstance(response, dict):
        raise TypeError(f"{expected_stage} response must be an object")
    return response


def _finance_baseline_inputs(
    finance_log: dict[str, Any],
    finance_response: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """Return Finance's replay snapshot and its exact JSON-path root.

    The durable contract stores ``baseline_inputs`` beside ``response``.
    Accepting it inside ``response`` as a fallback keeps transitional logs and
    direct parser fixtures readable without changing the canonical source path.
    """

    root_value = finance_log.get("baseline_inputs")
    if isinstance(root_value, dict):
        return root_value, "$.baseline_inputs"

    response_value = finance_response.get("baseline_inputs")
    if isinstance(response_value, dict):
        response_root = (
            "$.response.baseline_inputs"
            if isinstance(finance_log.get("response"), dict)
            else "$.baseline_inputs"
        )
        return response_value, response_root
    return {}, "$.baseline_inputs"


def _month_key(value: Any) -> str | None:
    """Normalize an ISO year/month without inventing a missing period."""

    text = str(value or "").strip()
    if (
        len(text) >= 7
        and text[4] == "-"
        and text[:4].isdigit()
        and text[5:7].isdigit()
        and 1 <= int(text[5:7]) <= 12
    ):
        return text[:7]
    return None


def _path_text(root: str, path: Iterable[str]) -> str:
    return "$." + ".".join((root, *path))


def _invoice_ids_for_order(
    baseline_inputs: dict[str, Any],
    order_id: str,
) -> set[str]:
    """Invoices 07_INVOICES bills against one order, by its explicit order_id."""
    rows = baseline_inputs.get("invoices")
    if not isinstance(rows, list):
        return set()
    return {
        str(row.get("invoice_id") or "").strip()
        for row in rows
        if isinstance(row, dict)
        and str(row.get("order_id") or "") == order_id
        and row.get("invoice_id")
    }


def _node_id(
    graph_id: str,
    node_type: CalculationNodeType,
    scope_type: CalculationScopeType,
    scope_id: str,
    canonical_key: str,
) -> str:
    return (
        f"{graph_id}:{node_type.value.lower()}:{scope_type.value.lower()}:"
        f"{scope_id}:{canonical_key}"
    )


def _edge_id(
    graph_id: str,
    relation: CalculationRelationType,
    source_id: str,
    target_id: str,
) -> str:
    return f"{graph_id}:{relation.value.lower()}:{source_id}->{target_id}"


def _canonical_evidence_scope(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    canonical = "_".join(
        part for part in value.strip().casefold().replace("-", "_").split("_") if part
    )
    if canonical in {"", "contract", "portfolio"}:
        return None
    return canonical


def _reads_delivery_date(node: Any) -> bool:
    """Whether this risk-rule node was scored on a delivery date.

    Reads the rule's own recorded evidence — the metric it observed and the
    columns it cited — so the graph stays right when the rule set changes. Only
    the column names come from the workbook; no rule id appears here.
    """
    payload = getattr(node, "value_json", None)
    if not isinstance(payload, dict):
        return False
    tokens: set[str] = set()
    for path in payload.get("evidence_paths") or []:
        tokens.add(str(path).rsplit(".", 1)[-1].casefold())
    for observed in payload.get("observed_metrics") or []:
        if isinstance(observed, dict) and observed.get("metric"):
            tokens.add(str(observed["metric"]).casefold())
    scope = _canonical_evidence_scope(payload.get("evidence_scope"))
    if scope:
        tokens.add(scope)
    return bool(tokens & DELIVERY_DATE_EVIDENCE)


def _metric_display(metric_key: str) -> tuple[str, str | None]:
    configured = DERIVED_RISK_METRICS.get(metric_key)
    if configured is not None:
        return configured
    return metric_key.replace("_", " ").title(), None


def _contract_invoice_summary(
    portfolio_analysis: dict[str, Any],
    contract_id: str,
) -> dict[str, Any] | None:
    margin_analysis = portfolio_analysis.get("margin_analysis")
    invoice_classification = portfolio_analysis.get("invoice_classification")
    if not isinstance(margin_analysis, dict) or not isinstance(
        invoice_classification, dict
    ):
        return None

    order_rows = margin_analysis.get("by_order")
    buckets = invoice_classification.get("buckets")
    if not isinstance(order_rows, list) or not isinstance(buckets, dict):
        return None

    order_ids = {
        str(order.get("order_id"))
        for order in order_rows
        if isinstance(order, dict)
        and str(order.get("contract_id") or "") == contract_id
        and order.get("order_id")
    }
    if not order_ids:
        return None

    scoped_records: list[tuple[str, dict[str, Any]]] = []
    for bucket_name, records in buckets.items():
        if not isinstance(records, list):
            continue
        for record in records:
            if (
                isinstance(record, dict)
                and str(record.get("order_id") or "") in order_ids
            ):
                scoped_records.append((str(bucket_name), record))

    def records_for(bucket_name: str) -> list[dict[str, Any]]:
        return [
            record
            for observed_bucket, record in scoped_records
            if observed_bucket == bucket_name
        ]

    def total(records: list[dict[str, Any]]) -> float:
        return sum(
            float(record.get("amount") or 0)
            for record in records
            if isinstance(record.get("amount"), (int, float))
        )

    paid = records_for("paid")
    overdue = records_for("overdue")
    not_issued = records_for("not_issued")
    open_current = records_for("open_current")
    invoice_ids = sorted(
        {
            str(record.get("invoice_id"))
            for _bucket, record in scoped_records
            if record.get("invoice_id")
        }
    )
    return {
        "invoice_count": len(invoice_ids),
        "issued_invoice_count": len(paid) + len(overdue) + len(open_current),
        "not_issued_invoice_count": len(not_issued),
        "paid_invoice_total": total(paid),
        "overdue_invoice_total": total(overdue),
        "open_current_invoice_total": total(open_current),
        "not_issued_invoice_total": total(not_issued),
        "invoice_ids": invoice_ids,
        "order_ids": sorted(order_ids),
        "scope_derivation": (
            "Filtered invoice_classification by order_id values belonging "
            f"to contract {contract_id}."
        ),
    }


class CalculationGraphParser:
    """Build one immutable graph pack from three baseline stage envelopes."""

    def parse(
        self,
        baseline_session_id: int,
        finance_log: dict[str, Any],
        risk_log: dict[str, Any],
        decision_log: dict[str, Any],
        *,
        graph_id: str | None = None,
    ) -> CalculationGraphPack:
        if baseline_session_id <= 0:
            raise ValueError("baseline_session_id must be positive")
        graph_id = graph_id or f"CALC-RUN-{baseline_session_id}"

        finance = _response(finance_log, "finance")
        risk = _response(risk_log, "risk")
        decision = _response(decision_log, "decision")
        baseline_inputs, baseline_inputs_path = _finance_baseline_inputs(
            finance_log,
            finance,
        )

        finance_packs = self._index_items(finance.get("packs"), "Finance", "packs")
        risk_packs = self._index_items(risk.get("packs"), "Risk", "packs")
        decision_cards = self._index_items(
            decision.get("decisions"), "Decision", "decisions"
        )
        portfolio_analysis = finance.get("portfolio_analysis")
        if not isinstance(portfolio_analysis, dict):
            portfolio_analysis = {}
        expected_contract_ids = list(finance_packs)
        if list(risk_packs) != expected_contract_ids:
            raise ValueError("Risk contracts do not match Finance contracts")
        if list(decision_cards) != expected_contract_ids:
            raise ValueError("Decision contracts do not match Finance contracts")

        nodes: dict[str, CalculationGraphNode] = {}
        edges: dict[str, CalculationGraphEdge] = {}
        metric_nodes: dict[tuple[str, str, str], CalculationGraphNode] = {}
        risk_nodes_by_contract: dict[str, list[CalculationGraphNode]] = {}

        portfolio_ids = {
            str(pack.get("company_id") or "PORTFOLIO")
            for pack in finance_packs.values()
        }
        if len(portfolio_ids) != 1:
            raise ValueError("One baseline graph must belong to one portfolio")
        portfolio_id = portfolio_ids.pop()
        portfolio_node = self._make_node(
            graph_id,
            baseline_session_id,
            CalculationNodeType.PORTFOLIO,
            CalculationScopeType.PORTFOLIO,
            portfolio_id,
            "portfolio",
            "Portfolio",
            value_json={"portfolio_id": portfolio_id},
            source_stage="FINANCE",
            source_json_path="$.response.packs[*].company_id",
        )
        nodes[portfolio_node.node_id] = portfolio_node

        portfolio_metrics_created = False
        cashflow_direct_cost_nodes: dict[str, CalculationGraphNode] = {}
        for contract_index, contract_id in enumerate(expected_contract_ids):
            finance_pack = finance_packs[contract_id]
            contract_node = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.CONTRACT,
                CalculationScopeType.CONTRACT,
                contract_id,
                "contract",
                str(finance_pack.get("contract_name") or contract_id),
                contract_id=contract_id,
                value_json={
                    "contract_id": contract_id,
                    "contract_name": finance_pack.get("contract_name"),
                },
                source_stage="FINANCE",
                source_json_path=f"$.response.packs[{contract_index}]",
            )
            nodes[contract_node.node_id] = contract_node
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.BELONGS_TO,
                contract_node,
                portfolio_node,
                source_stage="FINANCE",
            )

            for spec in CONTRACT_METRICS:
                metric = self._metric_node(
                    graph_id,
                    baseline_session_id,
                    finance_pack,
                    contract_index,
                    contract_id,
                    CalculationScopeType.CONTRACT,
                    spec,
                )
                if metric is None:
                    continue
                nodes[metric.node_id] = metric
                metric_nodes[("CONTRACT", contract_id, spec.canonical_key)] = metric
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.HAS_METRIC,
                    contract_node,
                    metric,
                    source_stage="FINANCE",
                )

            if not portfolio_metrics_created:
                for spec in PORTFOLIO_METRICS:
                    metric = self._metric_node(
                        graph_id,
                        baseline_session_id,
                        finance_pack,
                        contract_index,
                        portfolio_id,
                        CalculationScopeType.PORTFOLIO,
                        spec,
                    )
                    if metric is None:
                        continue
                    nodes[metric.node_id] = metric
                    metric_nodes[
                        ("PORTFOLIO", portfolio_id, spec.canonical_key)
                    ] = metric
                    self._add_edge(
                        edges,
                        graph_id,
                        CalculationRelationType.HAS_METRIC,
                        portfolio_node,
                        metric,
                        source_stage="FINANCE",
                    )
                cashflow_direct_cost_nodes = (
                    self._parse_cashflow_direct_cost_inputs(
                        graph_id,
                        baseline_session_id,
                        portfolio_id,
                        baseline_inputs,
                        baseline_inputs_path,
                        portfolio_analysis,
                        portfolio_node,
                        nodes,
                        edges,
                        metric_nodes,
                    )
                )
                portfolio_metrics_created = True

            self._bind_formula_edges(
                graph_id,
                contract_id,
                portfolio_id,
                metric_nodes,
                edges,
            )

            self._parse_order_estimated_cost_inputs(
                graph_id,
                baseline_session_id,
                contract_id,
                portfolio_analysis,
                contract_node,
                nodes,
                edges,
                metric_nodes,
            )
            self._bind_order_cost_cashflow_edges(
                graph_id,
                contract_id,
                baseline_inputs,
                baseline_inputs_path,
                cashflow_direct_cost_nodes,
                nodes,
                edges,
            )
            self._bind_invoice_due_date_cashflow_edges(
                graph_id,
                baseline_session_id,
                contract_id,
                baseline_inputs,
                baseline_inputs_path,
                contract_node,
                nodes,
                edges,
            )

            baseline_payment_terms = (
                self._parse_contract_payment_terms_input(
                    graph_id,
                    baseline_session_id,
                    contract_id,
                    baseline_inputs,
                    baseline_inputs_path,
                    contract_node,
                    nodes,
                    edges,
                )
            )
            team_inputs = self._parse_team_inputs(
                graph_id,
                baseline_session_id,
                contract_id,
                finance_pack,
                portfolio_analysis,
                contract_index,
                contract_node,
                nodes,
                edges,
            )
            legacy_payment_terms = team_inputs.get("payment_terms")
            if (
                baseline_payment_terms is not None
                and legacy_payment_terms is not None
            ):
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INPUT_TO,
                    baseline_payment_terms,
                    legacy_payment_terms,
                    formula_id="PAYMENT_TERMS_HANDOFF",
                    source_stage="FINANCE",
                    source_json_path=legacy_payment_terms.source_json_path,
                )
            effective_payment_terms = (
                legacy_payment_terms or baseline_payment_terms
            )
            self._bind_payment_terms_finance_outputs(
                graph_id,
                contract_id,
                effective_payment_terms,
                team_inputs,
                metric_nodes,
                edges,
            )

            risk_nodes_by_contract[contract_id] = self._parse_risk_rules(
                graph_id,
                baseline_session_id,
                contract_id,
                portfolio_id,
                risk_packs[contract_id],
                contract_index,
                nodes,
                edges,
                metric_nodes,
            )

            decision_node = self._parse_decision(
                graph_id,
                baseline_session_id,
                contract_id,
                decision_cards[contract_id],
                contract_index,
            )
            nodes[decision_node.node_id] = decision_node
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_DECISION,
                contract_node,
                decision_node,
                source_stage="DECISION",
            )
            bank_product_node = self._parse_bank_product(
                graph_id,
                baseline_session_id,
                contract_id,
                decision_cards[contract_id],
                contract_index,
            )
            for input_key, input_node in team_inputs.items():
                if input_key == "payment_terms" and bank_product_node is not None:
                    continue
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INFORMS,
                    input_node,
                    decision_node,
                    source_stage=input_node.source_stage,
                    source_json_path=input_node.source_json_path,
                )
            if (
                baseline_payment_terms is not None
                and legacy_payment_terms is None
                and bank_product_node is None
            ):
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INFORMS,
                    baseline_payment_terms,
                    decision_node,
                    source_stage="FINANCE",
                    source_json_path=baseline_payment_terms.source_json_path,
                )
            if bank_product_node is not None:
                nodes[bank_product_node.node_id] = bank_product_node
                if effective_payment_terms is not None:
                    self._add_edge(
                        edges,
                        graph_id,
                        CalculationRelationType.MATCHES_PRODUCT,
                        effective_payment_terms,
                        bank_product_node,
                        source_stage="DECISION",
                        source_json_path=decision_node.source_json_path,
                    )
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INFORMS,
                    bank_product_node,
                    decision_node,
                    source_stage="DECISION",
                    source_json_path=decision_node.source_json_path,
                )
            for risk_node in risk_nodes_by_contract[contract_id]:
                if (
                    risk_node.scope_type is not CalculationScopeType.CONTRACT
                    or risk_node.scope_id != contract_id
                ):
                    continue
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INFORMS,
                    risk_node,
                    decision_node,
                    source_stage="RISK",
                    source_json_path=risk_node.source_json_path,
                )
            for key in DIRECT_DECISION_METRICS:
                metric = metric_nodes.get(("CONTRACT", contract_id, key))
                if metric is not None:
                    self._add_edge(
                        edges,
                        graph_id,
                        CalculationRelationType.INFORMS,
                        metric,
                        decision_node,
                        source_stage="FINANCE",
                        source_json_path=metric.source_json_path,
                    )

            self._parse_delivery_deadline_inputs(
                graph_id,
                baseline_session_id,
                contract_id,
                baseline_inputs,
                baseline_inputs_path,
                contract_node,
                risk_nodes_by_contract[contract_id],
                decision_node,
                nodes,
                edges,
            )

        return CalculationGraphPack(
            graph_id=graph_id,
            baseline_session_id=baseline_session_id,
            status="BUILDING",
            nodes=list(nodes.values()),
            edges=list(edges.values()),
        )

    @staticmethod
    def _index_items(
        items: Any,
        stage: str,
        collection_name: str,
    ) -> dict[str, dict[str, Any]]:
        if not isinstance(items, list) or not items:
            raise ValueError(f"{stage} response requires non-empty {collection_name}")
        result: dict[str, dict[str, Any]] = {}
        for item in items:
            if not isinstance(item, dict):
                raise TypeError(f"{stage} {collection_name} items must be objects")
            contract_id = str(item.get("contract_id") or "").strip()
            if not contract_id:
                raise ValueError(f"{stage} item is missing contract_id")
            if contract_id in result:
                raise ValueError(f"{stage} contains duplicate contract_id={contract_id}")
            result[contract_id] = item
        return result

    @staticmethod
    def _make_node(
        graph_id: str,
        baseline_session_id: int,
        node_type: CalculationNodeType,
        scope_type: CalculationScopeType,
        scope_id: str,
        canonical_key: str,
        display_name: str,
        *,
        contract_id: str | None = None,
        value_json: Any = None,
        unit: str | None = None,
        formula_id: str | None = None,
        owner_agent: str | None = None,
        calculator: str | None = None,
        source_stage: str | None = None,
        source_json_path: str | None = None,
    ) -> CalculationGraphNode:
        return CalculationGraphNode(
            node_id=_node_id(
                graph_id, node_type, scope_type, scope_id, canonical_key
            ),
            graph_id=graph_id,
            baseline_session_id=baseline_session_id,
            node_type=node_type,
            canonical_key=canonical_key,
            display_name=display_name,
            scope_type=scope_type,
            scope_id=scope_id,
            contract_id=contract_id,
            value_json=value_json,
            unit=unit,
            formula_id=formula_id,
            owner_agent=owner_agent,
            calculator=calculator,
            source_stage=source_stage,
            source_json_path=source_json_path,
        )

    def _metric_node(
        self,
        graph_id: str,
        baseline_session_id: int,
        finance_pack: dict[str, Any],
        pack_index: int,
        scope_id: str,
        scope_type: CalculationScopeType,
        spec: MetricSpec,
    ) -> CalculationGraphNode | None:
        value = _dig(finance_pack, spec.path)
        if value is None:
            return None
        contract_id = (
            str(finance_pack["contract_id"])
            if scope_type is CalculationScopeType.CONTRACT
            else None
        )
        return self._make_node(
            graph_id,
            baseline_session_id,
            CalculationNodeType.METRIC,
            scope_type,
            scope_id,
            spec.canonical_key,
            spec.canonical_key.replace("_", " ").title(),
            contract_id=contract_id,
            value_json=value,
            unit=spec.unit,
            formula_id=spec.formula_id,
            owner_agent="FINANCE",
            calculator=spec.calculator,
            source_stage="FINANCE",
            source_json_path=_path_text(
                f"response.packs[{pack_index}]", spec.path
            ),
        )

    def _parse_order_estimated_cost_inputs(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        portfolio_analysis: dict[str, Any],
        contract_node: CalculationGraphNode,
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
        metric_nodes: dict[tuple[str, str, str], CalculationGraphNode],
    ) -> None:
        """Materialize order costs as impact seeds without recalculating them."""

        margin_analysis = portfolio_analysis.get("margin_analysis")
        if not isinstance(margin_analysis, dict):
            return
        order_rows = margin_analysis.get("by_order")
        if not isinstance(order_rows, list):
            return

        allocated_order_cost = metric_nodes.get(
            ("CONTRACT", contract_id, "allocated_order_cost")
        )
        if allocated_order_cost is None:
            return

        for order_index, order in enumerate(order_rows):
            if not isinstance(order, dict):
                continue
            if str(order.get("contract_id") or "") != contract_id:
                continue
            order_id = str(order.get("order_id") or "").strip()
            if not order_id:
                continue

            # New Finance packs preserve the source name. Historical payloads
            # used the generic alias ``cost`` for the same order-level value.
            source_field = (
                "estimated_cost" if "estimated_cost" in order else "cost"
            )
            estimated_cost = order.get(source_field)
            if estimated_cost is None:
                continue

            canonical_key = f"order:{order_id}:estimated_cost"
            source_json_path = (
                "$.response.portfolio_analysis.margin_analysis"
                f".by_order[{order_index}].{source_field}"
            )
            input_node = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.INPUT,
                CalculationScopeType.CONTRACT,
                contract_id,
                canonical_key,
                f"{order_id} Estimated Cost",
                contract_id=contract_id,
                value_json=estimated_cost,
                unit="VND",
                owner_agent="FINANCE",
                calculator="margin_analysis",
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )
            nodes[input_node.node_id] = input_node
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_INPUT,
                contract_node,
                input_node,
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.INPUT_TO,
                input_node,
                allocated_order_cost,
                formula_id="SUM_ORDER_ESTIMATED_COST",
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )

    def _parse_contract_payment_terms_input(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        baseline_inputs: dict[str, Any],
        baseline_inputs_path: str,
        contract_node: CalculationGraphNode,
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
    ) -> CalculationGraphNode | None:
        """Materialize an exact Crisis seed from Finance's immutable baseline.

        The response-level ``payment_terms`` node remains available for legacy
        graph consumers. This node is deliberately contract-qualified so a
        Crisis request never has to guess which contract owns the input.
        """

        contract_rows = baseline_inputs.get("contracts")
        if not isinstance(contract_rows, list):
            return None

        matches = [
            (contract_index, contract)
            for contract_index, contract in enumerate(contract_rows)
            if isinstance(contract, dict)
            and str(contract.get("contract_id") or "").strip() == contract_id
        ]
        if len(matches) > 1:
            raise ValueError(
                "Finance baseline contains duplicate contract "
                f"contract_id={contract_id}"
            )
        if not matches:
            return None

        contract_index, contract = matches[0]
        if (
            "payment_terms" not in contract
            or contract.get("payment_terms") is None
        ):
            return None

        source_json_path = (
            f"{baseline_inputs_path}.contracts[{contract_index}].payment_terms"
        )
        input_node = self._make_node(
            graph_id,
            baseline_session_id,
            CalculationNodeType.INPUT,
            CalculationScopeType.CONTRACT,
            contract_id,
            f"contract:{contract_id}:payment_terms",
            f"{contract_id} Payment Terms",
            contract_id=contract_id,
            value_json=contract.get("payment_terms"),
            unit="TEXT",
            owner_agent="FINANCE",
            source_stage="FINANCE",
            source_json_path=source_json_path,
        )
        nodes[input_node.node_id] = input_node
        self._add_edge(
            edges,
            graph_id,
            CalculationRelationType.HAS_INPUT,
            contract_node,
            input_node,
            source_stage="FINANCE",
            source_json_path=source_json_path,
        )
        return input_node

    def _parse_cashflow_direct_cost_inputs(
        self,
        graph_id: str,
        baseline_session_id: int,
        portfolio_id: str,
        baseline_inputs: dict[str, Any],
        baseline_inputs_path: str,
        portfolio_analysis: dict[str, Any],
        portfolio_node: CalculationGraphNode,
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
        metric_nodes: dict[tuple[str, str, str], CalculationGraphNode],
    ) -> dict[str, CalculationGraphNode]:
        """Build monthly liquidity dependencies from the immutable snapshot.

        No value is recalculated here. Raw cashflow fields come from
        ``baseline_inputs`` while Finance-owned monthly ``reserve_gap`` values
        are joined from the persisted liquidity result by month.
        """

        cashflow_rows = baseline_inputs.get("cashflow")
        if not isinstance(cashflow_rows, list):
            return {}

        liquidity_brief = portfolio_analysis.get("liquidity_brief")
        if not isinstance(liquidity_brief, dict):
            liquidity_brief = {}
        liquidity_rows = liquidity_brief.get("by_month")
        if not isinstance(liquidity_rows, list):
            liquidity_rows = []

        liquidity_by_month: dict[str, tuple[int, dict[str, Any]]] = {}
        for liquidity_index, liquidity_row in enumerate(liquidity_rows):
            if not isinstance(liquidity_row, dict):
                continue
            month = _month_key(liquidity_row.get("month"))
            if month is not None and month not in liquidity_by_month:
                liquidity_by_month[month] = (liquidity_index, liquidity_row)

        funding_need = metric_nodes.get(
            ("PORTFOLIO", portfolio_id, "funding_need")
        )
        if funding_need is None and "funding_need" in liquidity_brief:
            funding_need = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.METRIC,
                CalculationScopeType.PORTFOLIO,
                portfolio_id,
                "funding_need",
                "Funding Need",
                value_json=liquidity_brief.get("funding_need"),
                unit="VND",
                formula_id="PORTFOLIO_FUNDING_NEED",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=(
                    "$.response.portfolio_analysis"
                    ".liquidity_brief.funding_need"
                ),
            )
            nodes[funding_need.node_id] = funding_need
            metric_nodes[("PORTFOLIO", portfolio_id, "funding_need")] = (
                funding_need
            )
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_METRIC,
                portfolio_node,
                funding_need,
                source_stage="FINANCE",
                source_json_path=funding_need.source_json_path,
            )

        direct_cost_nodes: dict[str, CalculationGraphNode] = {}
        expected_in_nodes: dict[str, CalculationGraphNode] = {}
        expected_out_nodes: dict[str, CalculationGraphNode] = {}
        closing_cash_nodes: dict[str, CalculationGraphNode] = {}
        reserve_gap_nodes: dict[str, CalculationGraphNode] = {}

        for cashflow_index, cashflow_row in enumerate(cashflow_rows):
            if not isinstance(cashflow_row, dict):
                continue
            month = _month_key(cashflow_row.get("month"))
            if month is None or "direct_cost" not in cashflow_row:
                continue
            if month in direct_cost_nodes:
                raise ValueError(
                    "Finance baseline contains duplicate cashflow "
                    f"month={month}"
                )

            row_path = f"{baseline_inputs_path}.cashflow[{cashflow_index}]"
            direct_cost = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.INPUT,
                CalculationScopeType.PORTFOLIO,
                portfolio_id,
                f"cashflow:{month}:direct_cost",
                f"{month} Direct Cost",
                value_json=cashflow_row.get("direct_cost"),
                unit="VND",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=f"{row_path}.direct_cost",
            )
            expected_cash_in = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.METRIC,
                CalculationScopeType.PORTFOLIO,
                portfolio_id,
                f"cashflow:{month}:expected_cash_in",
                f"{month} Expected Cash In",
                value_json=cashflow_row.get("expected_cash_in"),
                unit="VND",
                formula_id="INVOICE_DUE_DATE_TO_EXPECTED_CASH_IN",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=(
                    f"{row_path}.expected_cash_in"
                    if "expected_cash_in" in cashflow_row
                    else None
                ),
            )
            expected_cash_out = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.METRIC,
                CalculationScopeType.PORTFOLIO,
                portfolio_id,
                f"cashflow:{month}:expected_cash_out",
                f"{month} Expected Cash Out",
                value_json=cashflow_row.get("expected_cash_out"),
                unit="VND",
                formula_id="CASH_OUT_WITH_DIRECT_COST",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=(
                    f"{row_path}.expected_cash_out"
                    if "expected_cash_out" in cashflow_row
                    else None
                ),
            )
            projected_closing_cash = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.METRIC,
                CalculationScopeType.PORTFOLIO,
                portfolio_id,
                f"cashflow:{month}:projected_closing_cash",
                f"{month} Projected Closing Cash",
                value_json=cashflow_row.get("projected_closing_cash"),
                unit="VND",
                formula_id="CUMULATIVE_CASHFLOW_DELTA",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=(
                    f"{row_path}.projected_closing_cash"
                    if "projected_closing_cash" in cashflow_row
                    else None
                ),
            )

            liquidity_match = liquidity_by_month.get(month)
            if "reserve_gap" in cashflow_row:
                reserve_gap_value = cashflow_row.get("reserve_gap")
                reserve_gap_path = f"{row_path}.reserve_gap"
            elif liquidity_match is not None:
                liquidity_index, liquidity_row = liquidity_match
                reserve_gap_value = liquidity_row.get("reserve_gap")
                reserve_gap_path = (
                    "$.response.portfolio_analysis.liquidity_brief"
                    f".by_month[{liquidity_index}].reserve_gap"
                )
            else:
                reserve_gap_value = None
                reserve_gap_path = None
            reserve_gap = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.METRIC,
                CalculationScopeType.PORTFOLIO,
                portfolio_id,
                f"cashflow:{month}:reserve_gap",
                f"{month} Reserve Gap",
                value_json=reserve_gap_value,
                unit="VND",
                formula_id="MONTHLY_RESERVE_GAP",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=reserve_gap_path,
            )

            for node in (
                direct_cost,
                expected_cash_in,
                expected_cash_out,
                projected_closing_cash,
                reserve_gap,
            ):
                nodes[node.node_id] = node
            direct_cost_nodes[month] = direct_cost
            expected_in_nodes[month] = expected_cash_in
            expected_out_nodes[month] = expected_cash_out
            closing_cash_nodes[month] = projected_closing_cash
            reserve_gap_nodes[month] = reserve_gap

            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_INPUT,
                portfolio_node,
                direct_cost,
                source_stage="FINANCE",
                source_json_path=direct_cost.source_json_path,
            )
            for metric in (
                expected_cash_in,
                expected_cash_out,
                projected_closing_cash,
                reserve_gap,
            ):
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.HAS_METRIC,
                    portfolio_node,
                    metric,
                    source_stage="FINANCE",
                    source_json_path=metric.source_json_path,
                )
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.INPUT_TO,
                direct_cost,
                expected_cash_out,
                formula_id="CASH_OUT_WITH_DIRECT_COST",
                source_stage="FINANCE",
                source_json_path=direct_cost.source_json_path,
            )

        # An outflow delta changes the same month's closing cash and remains in
        # every later closing balance. This is dependency topology only; the
        # actual cumulative delta is applied by Finance's scenario calculator.
        ordered_months = sorted(direct_cost_nodes)
        for source_index, source_month in enumerate(ordered_months):
            expected_cash_out = expected_out_nodes[source_month]
            for affected_month in ordered_months[source_index:]:
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INPUT_TO,
                    expected_cash_out,
                    closing_cash_nodes[affected_month],
                    formula_id="CUMULATIVE_CASHFLOW_DELTA",
                    source_stage="FINANCE",
                    source_json_path=expected_cash_out.source_json_path,
                )

        # A delayed invoice removes expected cash-in from its original due
        # month and adds it at the new due month. Each monthly cash-in therefore
        # affects its own and every later closing balance.
        for source_index, source_month in enumerate(ordered_months):
            expected_cash_in = expected_in_nodes[source_month]
            for affected_month in ordered_months[source_index:]:
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INPUT_TO,
                    expected_cash_in,
                    closing_cash_nodes[affected_month],
                    formula_id="CUMULATIVE_CASH_IN_DELTA",
                    source_stage="FINANCE",
                    source_json_path=expected_cash_in.source_json_path,
                )

        for month in ordered_months:
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.INPUT_TO,
                closing_cash_nodes[month],
                reserve_gap_nodes[month],
                formula_id="MONTHLY_RESERVE_GAP",
                source_stage="FINANCE",
                source_json_path=closing_cash_nodes[month].source_json_path,
            )
            if funding_need is not None:
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INPUT_TO,
                    reserve_gap_nodes[month],
                    funding_need,
                    formula_id="PORTFOLIO_FUNDING_NEED",
                    source_stage="FINANCE",
                    source_json_path=reserve_gap_nodes[month].source_json_path,
                )

        return direct_cost_nodes

    def _bind_order_cost_cashflow_edges(
        self,
        graph_id: str,
        contract_id: str,
        baseline_inputs: dict[str, Any],
        baseline_inputs_path: str,
        direct_cost_nodes: dict[str, CalculationGraphNode],
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
    ) -> None:
        """Connect an order cost to monthly cost-allocation targets by period."""

        order_rows = baseline_inputs.get("orders")
        if not isinstance(order_rows, list) or not direct_cost_nodes:
            return
        input_nodes_by_key = {
            node.canonical_key: node
            for node in nodes.values()
            if node.node_type is CalculationNodeType.INPUT
            and node.scope_type is CalculationScopeType.CONTRACT
            and node.scope_id == contract_id
        }

        for order_index, order in enumerate(order_rows):
            if not isinstance(order, dict):
                continue
            if str(order.get("contract_id") or "") != contract_id:
                continue
            order_id = str(order.get("order_id") or "").strip()
            estimated_cost = input_nodes_by_key.get(
                f"order:{order_id}:estimated_cost"
            )
            if estimated_cost is None:
                continue
            start_month = _month_key(order.get("order_date"))
            due_month = _month_key(order.get("due_date"))
            if (
                start_month is None
                or due_month is None
                or due_month < start_month
            ):
                continue
            source_json_path = (
                f"{baseline_inputs_path}.orders[{order_index}].estimated_cost"
                if "estimated_cost" in order
                else f"{baseline_inputs_path}.orders[{order_index}]"
            )
            for month, direct_cost in sorted(direct_cost_nodes.items()):
                if not start_month <= month <= due_month:
                    continue
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INPUT_TO,
                    estimated_cost,
                    direct_cost,
                    formula_id="EVEN_ORDER_COST_ALLOCATION",
                    source_stage="FINANCE",
                    source_json_path=source_json_path,
                )

    def _parse_delivery_deadline_inputs(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        baseline_inputs: dict[str, Any],
        baseline_inputs_path: str,
        contract_node: CalculationGraphNode,
        risk_nodes: list[CalculationGraphNode],
        decision_node: CalculationGraphNode,
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
    ) -> None:
        """Materialize the delivery dates a ``deadline_change`` can move.

        Sheet ``17_CRISIS_CARD_TEMPLATE`` assigns this crisis field to Risk &
        Compliance: a moved date changes delivery-risk and penalty exposure, so
        the seeds depend on risk rules and the decision, not on the cashflow
        calculators.
        """

        contract_risk_nodes = [
            node
            for node in risk_nodes
            if node.scope_type is CalculationScopeType.CONTRACT
            and node.scope_id == contract_id
        ]
        # A moved date reaches only the rules that actually read a delivery date.
        # Wiring it to every contract rule made the impact trace claim an end-date
        # shift drives the document, amount and confidence rules, which it does
        # not. Each rule carries the evidence it was scored on, so the edge is
        # decided from that rather than from a rule id: a different rule set, or
        # a rule rewritten to read another column, stays correct on its own.
        delivery_risk_nodes = [
            node for node in contract_risk_nodes if _reads_delivery_date(node)
        ]
        # No rule declaring delivery evidence means the pack cannot say which
        # rules the date reaches. Keeping every edge is noisy but complete, and
        # losing the whole chain would be worse than the noise.
        if delivery_risk_nodes:
            contract_risk_nodes = delivery_risk_nodes

        def bind(node: CalculationGraphNode) -> None:
            nodes[node.node_id] = node
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_INPUT,
                contract_node,
                node,
                source_stage="FINANCE",
                source_json_path=node.source_json_path,
            )
            for risk_node in contract_risk_nodes:
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.EVALUATED_BY,
                    node,
                    risk_node,
                    formula_id="DELIVERY_DEADLINE_TO_RISK_RULE",
                    source_stage="RISK",
                    source_json_path=node.source_json_path,
                )
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.INFORMS,
                node,
                decision_node,
                source_stage="DECISION",
                source_json_path=node.source_json_path,
            )

        contract_rows = baseline_inputs.get("contracts")
        if isinstance(contract_rows, list):
            for contract_index, contract in enumerate(contract_rows):
                if not isinstance(contract, dict):
                    continue
                if str(contract.get("contract_id") or "").strip() != contract_id:
                    continue
                if contract.get("end_date") is None:
                    break
                bind(
                    self._make_node(
                        graph_id,
                        baseline_session_id,
                        CalculationNodeType.INPUT,
                        CalculationScopeType.CONTRACT,
                        contract_id,
                        f"contract:{contract_id}:end_date",
                        f"{contract_id} Contract End Date",
                        contract_id=contract_id,
                        value_json=contract.get("end_date"),
                        unit="DATE",
                        owner_agent="FINANCE",
                        source_stage="FINANCE",
                        source_json_path=(
                            f"{baseline_inputs_path}.contracts"
                            f"[{contract_index}].end_date"
                        ),
                    )
                )
                break

        order_rows = baseline_inputs.get("orders")
        if not isinstance(order_rows, list):
            return
        for order_index, order in enumerate(order_rows):
            if not isinstance(order, dict):
                continue
            if str(order.get("contract_id") or "") != contract_id:
                continue
            order_id = str(order.get("order_id") or "").strip()
            if not order_id or order.get("due_date") is None:
                continue
            order_source_path = (
                f"{baseline_inputs_path}.orders[{order_index}].due_date"
            )
            delivery_node = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.INPUT,
                CalculationScopeType.CONTRACT,
                contract_id,
                f"order:{order_id}:due_date",
                f"{order_id} Order Due Date",
                contract_id=contract_id,
                value_json=order.get("due_date"),
                unit="DATE",
                owner_agent="FINANCE",
                source_stage="FINANCE",
                source_json_path=order_source_path,
            )
            bind(delivery_node)
            # 07_INVOICES bills an order once it is delivered, so the delivery
            # date governs its receipt. The invoice node and its edge into the
            # cashflow month already exist; without this link a deadline Crisis
            # Card lights up the risk rules and none of the cash it moves, and
            # the picture contradicts the figures the engine produces.
            receipt_node = next(
                (
                    node
                    for node in nodes.values()
                    if node.canonical_key.startswith("invoice:")
                    and node.canonical_key.endswith(":due_date")
                    and node.canonical_key.split(":")[1] in _invoice_ids_for_order(
                        baseline_inputs, order_id
                    )
                ),
                None,
            )
            if receipt_node is not None:
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INPUT_TO,
                    delivery_node,
                    receipt_node,
                    formula_id="ORDER_DUE_DATE_TO_INVOICE_DUE_DATE",
                    source_stage="FINANCE",
                    source_json_path=order_source_path,
                )

    def _bind_invoice_due_date_cashflow_edges(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        baseline_inputs: dict[str, Any],
        baseline_inputs_path: str,
        contract_node: CalculationGraphNode,
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
    ) -> None:
        """Connect unpaid invoice due dates to their forecast receipt month."""

        order_rows = baseline_inputs.get("orders")
        invoice_rows = baseline_inputs.get("invoices")
        if not isinstance(order_rows, list) or not isinstance(invoice_rows, list):
            return
        contract_order_ids = {
            str(order.get("order_id") or "")
            for order in order_rows
            if isinstance(order, dict)
            and str(order.get("contract_id") or "") == contract_id
        }
        if not contract_order_ids:
            return
        expected_in_nodes = {
            node.canonical_key: node
            for node in nodes.values()
            if node.canonical_key.startswith("cashflow:")
            and node.canonical_key.endswith(":expected_cash_in")
        }
        if not expected_in_nodes:
            return

        paid_statuses = {"paid", "settled", "cancelled", "canceled"}
        for invoice_index, invoice in enumerate(invoice_rows):
            if not isinstance(invoice, dict):
                continue
            if str(invoice.get("order_id") or "") not in contract_order_ids:
                continue
            if invoice.get("paid_date") is not None or str(
                invoice.get("status") or ""
            ).strip().casefold() in paid_statuses:
                continue
            invoice_id = str(invoice.get("invoice_id") or "").strip()
            due_month = _month_key(invoice.get("due_date"))
            if not invoice_id or due_month is None:
                continue
            expected_cash_in = expected_in_nodes.get(
                f"cashflow:{due_month}:expected_cash_in"
            )
            if expected_cash_in is None:
                # The new receipt is allowed to move beyond the forecast
                # horizon; only baseline due months represented in cashflow
                # have a dependency edge.
                continue
            source_json_path = (
                f"{baseline_inputs_path}.invoices[{invoice_index}].due_date"
            )
            input_node = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.INPUT,
                CalculationScopeType.CONTRACT,
                contract_id,
                f"invoice:{invoice_id}:due_date",
                f"{invoice_id} Invoice Due Date",
                contract_id=contract_id,
                value_json=invoice.get("due_date"),
                unit="DATE",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )
            nodes[input_node.node_id] = input_node
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_INPUT,
                contract_node,
                input_node,
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.INPUT_TO,
                input_node,
                expected_cash_in,
                formula_id="INVOICE_DUE_DATE_TO_EXPECTED_CASH_IN",
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )

            # The due date says *when* the receipt lands; the amount says how
            # much of it does. A customer paying short moves the second without
            # touching the first, so it needs its own seed or a payment_change
            # announcing a shortfall has no node to start from.
            amount_json_path = (
                f"{baseline_inputs_path}.invoices[{invoice_index}]"
                ".invoice_amount"
            )
            amount_node = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.INPUT,
                CalculationScopeType.CONTRACT,
                contract_id,
                f"invoice:{invoice_id}:invoice_amount",
                f"{invoice_id} Invoice Amount",
                contract_id=contract_id,
                value_json=invoice.get("invoice_amount"),
                unit="VND",
                owner_agent="FINANCE",
                calculator="liquidity_funding",
                source_stage="FINANCE",
                source_json_path=amount_json_path,
            )
            nodes[amount_node.node_id] = amount_node
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_INPUT,
                contract_node,
                amount_node,
                source_stage="FINANCE",
                source_json_path=amount_json_path,
            )
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.INPUT_TO,
                amount_node,
                expected_cash_in,
                formula_id="INVOICE_AMOUNT_TO_EXPECTED_CASH_IN",
                source_stage="FINANCE",
                source_json_path=amount_json_path,
            )

    def _parse_team_inputs(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        finance_pack: dict[str, Any],
        portfolio_analysis: dict[str, Any],
        pack_index: int,
        contract_node: CalculationGraphNode,
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
    ) -> dict[str, CalculationGraphNode]:
        finance_details = finance_pack.get("finance_details")
        if not isinstance(finance_details, dict):
            finance_details = {}

        result: dict[str, CalculationGraphNode] = {}

        def add_input(
            canonical_key: str,
            display_name: str,
            value_json: Any,
            source_json_path: str,
        ) -> None:
            input_node = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.INPUT,
                CalculationScopeType.CONTRACT,
                contract_id,
                canonical_key,
                display_name,
                contract_id=contract_id,
                value_json=value_json,
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )
            nodes[input_node.node_id] = input_node
            result[canonical_key] = input_node
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.HAS_INPUT,
                contract_node,
                input_node,
                source_stage="FINANCE",
                source_json_path=source_json_path,
            )

        invoice_summary = None
        direct_invoice_metrics = finance_details.get("invoice_metrics")
        if isinstance(direct_invoice_metrics, dict):
            invoice_summary = direct_invoice_metrics
            invoice_source_path = (
                f"$.response.packs[{pack_index}].finance_details.invoice_metrics"
            )
        else:
            execution_finance = finance_details.get("execution_finance")
            if isinstance(execution_finance, dict) and isinstance(
                execution_finance.get("invoice_totals"), dict
            ):
                invoice_summary = execution_finance["invoice_totals"]
                invoice_source_path = (
                    f"$.response.packs[{pack_index}]"
                    ".finance_details.execution_finance.invoice_totals"
                )
            else:
                invoice_summary = _contract_invoice_summary(
                    portfolio_analysis,
                    contract_id,
                )
                invoice_source_path = (
                    "$.response.portfolio_analysis.invoice_classification"
                )
        if isinstance(invoice_summary, dict):
            invoice_count = invoice_summary.get("invoice_count")
            add_input(
                "invoice_inputs",
                (
                    f"Invoice inputs · {invoice_count} invoice"
                    if invoice_count is not None
                    else "Invoice inputs"
                ),
                invoice_summary,
                invoice_source_path,
            )

        funding_need = finance_details.get("funding_need")
        if isinstance(funding_need, dict):
            funding_status = str(
                funding_need.get("requested_amount_status") or "UNKNOWN"
            )
            add_input(
                "funding_need_status",
                f"Funding need · {funding_status}",
                {
                    **funding_need,
                    "requested_amount": finance_pack.get("requested_amount"),
                },
                f"$.response.packs[{pack_index}].finance_details.funding_need",
            )

        contract_status = finance_details.get("contract_status")
        contract_lifecycle = finance_details.get("contract_lifecycle")
        if contract_status is not None or contract_lifecycle is not None:
            status_label = str(contract_status or contract_lifecycle)
            add_input(
                "contract_status_lifecycle",
                f"Contract status · {status_label}",
                {
                    "contract_status": contract_status,
                    "contract_lifecycle": contract_lifecycle,
                    "assessment_type": finance_details.get("assessment_type"),
                },
                f"$.response.packs[{pack_index}].finance_details.contract_status",
            )

        payment_terms = finance_details.get("payment_terms")
        if payment_terms is not None:
            add_input(
                "payment_terms",
                f"Payment terms · {payment_terms}",
                payment_terms,
                f"$.response.packs[{pack_index}].finance_details.payment_terms",
            )

        return result

    def _bind_payment_terms_finance_outputs(
        self,
        graph_id: str,
        contract_id: str,
        payment_terms: CalculationGraphNode | None,
        team_inputs: dict[str, CalculationGraphNode],
        metric_nodes: dict[tuple[str, str, str], CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
    ) -> None:
        """Bind only Finance outputs that are actually derived from the terms."""

        if payment_terms is None:
            return

        outputs = [
            team_inputs.get("funding_need_status"),
            metric_nodes.get(("CONTRACT", contract_id, "requested_amount")),
        ]
        for output in outputs:
            if output is None:
                continue
            self._add_edge(
                edges,
                graph_id,
                CalculationRelationType.INPUT_TO,
                payment_terms,
                output,
                formula_id="RESOLVE_FUNDING_TERM_AMOUNT",
                source_stage="FINANCE",
                source_json_path=output.source_json_path,
            )

    def _bind_formula_edges(
        self,
        graph_id: str,
        contract_id: str,
        portfolio_id: str,
        metric_nodes: dict[tuple[str, str, str], CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
    ) -> None:
        for (scope, scope_id, _key), output in list(metric_nodes.items()):
            if scope_id not in {contract_id, portfolio_id} or not output.formula_id:
                continue
            for input_key in FORMULA_INPUTS.get(output.formula_id, ()):
                source = metric_nodes.get((scope, scope_id, input_key))
                if source is None:
                    continue
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.INPUT_TO,
                    source,
                    output,
                    formula_id=output.formula_id,
                    source_stage="FINANCE",
                    source_json_path=output.source_json_path,
                )

    def _parse_risk_rules(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        portfolio_id: str,
        risk_pack: dict[str, Any],
        pack_index: int,
        nodes: dict[str, CalculationGraphNode],
        edges: dict[str, CalculationGraphEdge],
        metric_nodes: dict[tuple[str, str, str], CalculationGraphNode],
    ) -> list[CalculationGraphNode]:
        evaluations = risk_pack.get("rule_evaluations")
        if not isinstance(evaluations, list):
            raise ValueError(f"Risk pack {contract_id} requires rule_evaluations")
        result: list[CalculationGraphNode] = []
        for rule_index, evaluation in enumerate(evaluations):
            if not isinstance(evaluation, dict):
                raise TypeError("Risk rule evaluation must be an object")
            rule_id = str(evaluation.get("rule_id") or "").strip()
            if not rule_id:
                raise ValueError("Risk rule evaluation is missing rule_id")
            scope = str(evaluation.get("scope") or "CONTRACT").upper()
            scope_type = (
                CalculationScopeType.PORTFOLIO
                if scope == "PORTFOLIO"
                else CalculationScopeType.CONTRACT
            )
            scope_id = portfolio_id if scope_type.value == "PORTFOLIO" else contract_id
            source_path = (
                f"$.response.packs[{pack_index}].rule_evaluations[{rule_index}]"
            )
            rule_node = self._make_node(
                graph_id,
                baseline_session_id,
                CalculationNodeType.RISK_RULE,
                scope_type,
                scope_id,
                rule_id,
                rule_id,
                contract_id=(
                    contract_id
                    if scope_type is CalculationScopeType.CONTRACT
                    else None
                ),
                value_json={
                    "status": evaluation.get("status"),
                    "severity": evaluation.get("severity"),
                    "observed_value": evaluation.get("observed_value"),
                    "observed_metrics": evaluation.get("observed_metrics") or [],
                    "comparison_operator": evaluation.get("comparison_operator"),
                    "comparison_value": evaluation.get("comparison_value"),
                    "message": evaluation.get("message"),
                    "required_action": evaluation.get("required_action"),
                    "missing_fields": evaluation.get("missing_fields") or [],
                    "evidence_sources": evaluation.get("evidence_sources") or [],
                    "evidence_paths": evaluation.get("evidence_paths") or [],
                    "evidence_scope": evaluation.get("evidence_scope"),
                    "evidence_record_ids": (
                        evaluation.get("evidence_record_ids") or []
                    ),
                },
                source_stage="RISK",
                source_json_path=source_path,
            )
            existing_rule = nodes.get(rule_node.node_id)
            if existing_rule is None:
                nodes[rule_node.node_id] = rule_node
            else:
                rule_node = existing_rule
            result.append(rule_node)

            metric_keys = {
                str(path).rsplit(".", 1)[-1]
                for path in evaluation.get("evidence_paths") or []
                if str(path).startswith("finance_details.")
            }
            for observed in evaluation.get("observed_metrics") or []:
                if isinstance(observed, dict) and observed.get("metric"):
                    metric_keys.add(str(observed["metric"]))
            if (
                str(evaluation.get("status") or "").upper() == "NOT_TRIGGERED"
                and not metric_keys
                and evaluation.get("observed_value") is not None
            ):
                derived_metric_key = _canonical_evidence_scope(
                    evaluation.get("evidence_scope")
                )
                if derived_metric_key:
                    metric_keys.add(derived_metric_key)

            for metric_key in metric_keys:
                metric = metric_nodes.get((scope_type.value, scope_id, metric_key))
                if metric is None:
                    metric = self._observed_metric_node(
                        graph_id,
                        baseline_session_id,
                        scope_type,
                        scope_id,
                        contract_id,
                        metric_key,
                        evaluation,
                        source_path,
                    )
                    nodes[metric.node_id] = metric
                    metric_nodes[(scope_type.value, scope_id, metric_key)] = metric
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.EVALUATED_BY,
                    metric,
                    rule_node,
                    source_stage="RISK",
                    source_json_path=source_path,
                )
            if str(evaluation.get("status") or "").upper() == "NOT_APPLICABLE":
                evidence_node = self._applicability_evidence_node(
                    graph_id,
                    baseline_session_id,
                    scope_type,
                    scope_id,
                    contract_id,
                    rule_id,
                    evaluation,
                    source_path,
                )
                nodes[evidence_node.node_id] = evidence_node
                self._add_edge(
                    edges,
                    graph_id,
                    CalculationRelationType.EXPLAINS,
                    evidence_node,
                    rule_node,
                    source_stage="RISK",
                    source_json_path=source_path + ".message",
                )
        return result

    def _observed_metric_node(
        self,
        graph_id: str,
        baseline_session_id: int,
        scope_type: CalculationScopeType,
        scope_id: str,
        contract_id: str,
        metric_key: str,
        evaluation: dict[str, Any],
        source_path: str,
    ) -> CalculationGraphNode:
        observed_value = None
        for observed in evaluation.get("observed_metrics") or []:
            if isinstance(observed, dict) and observed.get("metric") == metric_key:
                observed_value = observed.get("value")
                break
        if observed_value is None:
            observed_value = evaluation.get("observed_value")
        display_name, unit = _metric_display(metric_key)
        return self._make_node(
            graph_id,
            baseline_session_id,
            CalculationNodeType.METRIC,
            scope_type,
            scope_id,
            metric_key,
            display_name,
            contract_id=(
                contract_id
                if scope_type is CalculationScopeType.CONTRACT
                else None
            ),
            value_json=observed_value,
            unit=unit,
            source_stage="RISK",
            source_json_path=(
                source_path + ".observed_metrics"
                if evaluation.get("observed_metrics")
                else source_path + ".observed_value"
            ),
        )

    def _applicability_evidence_node(
        self,
        graph_id: str,
        baseline_session_id: int,
        scope_type: CalculationScopeType,
        scope_id: str,
        contract_id: str,
        rule_id: str,
        evaluation: dict[str, Any],
        source_path: str,
    ) -> CalculationGraphNode:
        return self._make_node(
            graph_id,
            baseline_session_id,
            CalculationNodeType.EVIDENCE,
            scope_type,
            scope_id,
            f"{rule_id.casefold()}_applicability_reason",
            f"Lý do {rule_id} không áp dụng",
            contract_id=(
                contract_id
                if scope_type is CalculationScopeType.CONTRACT
                else None
            ),
            value_json={
                "reason": evaluation.get("message")
                or "Không có dữ liệu áp dụng cho quy tắc này.",
                "evidence_scope": evaluation.get("evidence_scope"),
                "evidence_sources": evaluation.get("evidence_sources") or [],
                "evidence_paths": evaluation.get("evidence_paths") or [],
            },
            source_stage="RISK",
            source_json_path=source_path + ".message",
        )

    def _parse_decision(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        decision: dict[str, Any],
        decision_index: int,
    ) -> CalculationGraphNode:
        return self._make_node(
            graph_id,
            baseline_session_id,
            CalculationNodeType.DECISION,
            CalculationScopeType.CONTRACT,
            contract_id,
            "decision",
            f"Decision {contract_id}",
            contract_id=contract_id,
            value_json={
                "recommended_option": decision.get("recommended_option"),
                "decision_status": decision.get("decision_status"),
                "capital_need": decision.get("capital_need"),
                "funding_need_type": decision.get("funding_need_type"),
                "risk_level": decision.get("risk_level"),
                "review_priority": decision.get("review_priority"),
                "protective_condition": decision.get("protective_condition"),
                "selected_bank_product_id": decision.get(
                    "selected_bank_product_id"
                ),
                "selected_bank_product_name": decision.get(
                    "selected_bank_product_name"
                ),
                "bank_precheck_status": decision.get("bank_precheck_status"),
            },
            source_stage="DECISION",
            source_json_path=f"$.response.decisions[{decision_index}]",
        )

    def _parse_bank_product(
        self,
        graph_id: str,
        baseline_session_id: int,
        contract_id: str,
        decision: dict[str, Any],
        decision_index: int,
    ) -> CalculationGraphNode | None:
        product_id = str(
            decision.get("selected_bank_product_id") or ""
        ).strip()
        if not product_id:
            return None
        product_name = str(
            decision.get("selected_bank_product_name") or product_id
        )
        return self._make_node(
            graph_id,
            baseline_session_id,
            CalculationNodeType.BANK_PRODUCT,
            CalculationScopeType.CONTRACT,
            contract_id,
            product_id,
            f"{product_id} · {product_name}",
            contract_id=contract_id,
            value_json={
                "product_id": product_id,
                "product_name": product_name,
                "funding_need_type": decision.get("funding_need_type"),
                "bank_precheck_status": decision.get("bank_precheck_status"),
            },
            source_stage="DECISION",
            source_json_path=(
                f"$.response.decisions[{decision_index}]"
                ".selected_bank_product_id"
            ),
        )

    @staticmethod
    def _add_edge(
        edges: dict[str, CalculationGraphEdge],
        graph_id: str,
        relation: CalculationRelationType,
        source: CalculationGraphNode,
        target: CalculationGraphNode,
        *,
        formula_id: str | None = None,
        source_stage: str | None = None,
        source_json_path: str | None = None,
    ) -> None:
        edge_id = _edge_id(graph_id, relation, source.node_id, target.node_id)
        edges.setdefault(
            edge_id,
            CalculationGraphEdge(
                edge_id=edge_id,
                graph_id=graph_id,
                from_node_id=source.node_id,
                to_node_id=target.node_id,
                relation_type=relation,
                formula_id=formula_id,
                source_stage=source_stage,
                source_json_path=source_json_path,
            ),
        )


__all__ = [
    "CONTRACT_METRICS",
    "CalculationGraphParser",
    "DIRECT_DECISION_METRICS",
    "FORMULA_INPUTS",
    "PORTFOLIO_METRICS",
]
