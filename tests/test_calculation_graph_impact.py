from __future__ import annotations

import pytest

from app.schema.calculation_graph import (
    CalculationGraphEdge,
    CalculationGraphNode,
    CalculationGraphPack,
    CalculationNodeType,
    CalculationRelationType,
    CalculationScopeType,
)
from app.service.calculation_graph_service import get_impacted_nodes_from_pack


def _node(
    key: str,
    node_type: CalculationNodeType,
    *,
    scope_id: str = "CON-005",
) -> CalculationGraphNode:
    return CalculationGraphNode(
        node_id=f"node:{scope_id}:{key}",
        graph_id="GRAPH-1",
        baseline_session_id=82,
        node_type=node_type,
        canonical_key=key,
        display_name=key,
        scope_type=CalculationScopeType.CONTRACT,
        scope_id=scope_id,
        contract_id=scope_id,
    )


def _edge(
    source: CalculationGraphNode,
    target: CalculationGraphNode,
) -> CalculationGraphEdge:
    return CalculationGraphEdge(
        edge_id=f"edge:{source.node_id}:{target.node_id}",
        graph_id="GRAPH-1",
        from_node_id=source.node_id,
        to_node_id=target.node_id,
        relation_type=CalculationRelationType.INPUT_TO,
    )


def test_impact_query_returns_shortest_dependency_closure() -> None:
    seed = _node(
        "order:ORD-007:estimated_cost",
        CalculationNodeType.INPUT,
    )
    allocated_cost = _node("allocated_order_cost", CalculationNodeType.METRIC)
    margin_amount = _node(
        "allocated_order_margin_amount",
        CalculationNodeType.METRIC,
    )
    margin_rate = _node(
        "allocated_order_margin_rate",
        CalculationNodeType.METRIC,
    )
    pack = CalculationGraphPack(
        graph_id="GRAPH-1",
        baseline_session_id=82,
        status="ACTIVE",
        nodes=[seed, allocated_cost, margin_amount, margin_rate],
        edges=[
            _edge(seed, allocated_cost),
            _edge(allocated_cost, margin_amount),
            _edge(allocated_cost, margin_rate),
        ],
    )

    impact = get_impacted_nodes_from_pack(
        pack,
        "order:ORD-007:estimated_cost",
    )

    assert impact["changed_node"]["canonical_key"] == seed.canonical_key
    assert [
        (item["canonical_key"], item["depth"])
        for item in impact["impacted_nodes"]
    ] == [
        ("allocated_order_cost", 1),
        ("allocated_order_margin_amount", 2),
        ("allocated_order_margin_rate", 2),
    ]
    assert impact["required_calculators"] == ["margin_analysis"]


def test_impact_query_requires_scope_for_ambiguous_generic_key() -> None:
    first = _node("payment_terms", CalculationNodeType.INPUT)
    second = _node(
        "payment_terms",
        CalculationNodeType.INPUT,
        scope_id="CON-006",
    )
    pack = CalculationGraphPack(
        graph_id="GRAPH-1",
        baseline_session_id=82,
        status="ACTIVE",
        nodes=[first, second],
    )

    with pytest.raises(ValueError, match="ambiguous"):
        get_impacted_nodes_from_pack(pack, "payment_terms")

    impact = get_impacted_nodes_from_pack(
        pack,
        "payment_terms",
        scope_id="CON-006",
    )
    assert impact["changed_node"]["scope_id"] == "CON-006"


def test_impact_query_rejects_unknown_seed() -> None:
    seed = _node("allocated_order_cost", CalculationNodeType.METRIC)
    pack = CalculationGraphPack(
        graph_id="GRAPH-1",
        baseline_session_id=82,
        status="ACTIVE",
        nodes=[seed],
    )

    with pytest.raises(LookupError, match="seed not found"):
        get_impacted_nodes_from_pack(pack, "order:ORD-404:estimated_cost")
