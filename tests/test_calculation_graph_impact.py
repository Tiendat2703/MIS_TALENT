from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.database.neo4j_calculation_graph import (
    Neo4jCalculationGraphRepository,
)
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
    relation: CalculationRelationType = CalculationRelationType.INPUT_TO,
) -> CalculationGraphEdge:
    return CalculationGraphEdge(
        edge_id=f"edge:{source.node_id}:{target.node_id}",
        graph_id="GRAPH-1",
        from_node_id=source.node_id,
        to_node_id=target.node_id,
        relation_type=relation,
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


def test_impact_query_follows_payment_product_matching() -> None:
    payment_terms = _node(
        "contract:CON-005:payment_terms",
        CalculationNodeType.INPUT,
    )
    bank_product = _node("BANKPROD-003", CalculationNodeType.BANK_PRODUCT)
    decision = _node("decision", CalculationNodeType.DECISION)
    pack = CalculationGraphPack(
        graph_id="GRAPH-1",
        baseline_session_id=82,
        status="ACTIVE",
        nodes=[payment_terms, bank_product, decision],
        edges=[
            _edge(
                payment_terms,
                bank_product,
                CalculationRelationType.MATCHES_PRODUCT,
            ),
            _edge(
                bank_product,
                decision,
                CalculationRelationType.INFORMS,
            ),
        ],
    )

    impact = get_impacted_nodes_from_pack(
        pack,
        "contract:CON-005:payment_terms",
        scope_id="CON-005",
    )

    assert [
        (item["canonical_key"], item["depth"])
        for item in impact["impacted_nodes"]
    ] == [
        ("BANKPROD-003", 1),
        ("decision", 2),
    ]


def test_neo4j_impact_query_uses_payment_product_relation() -> None:
    captured: dict[str, object] = {}

    class FakeTransaction:
        def run(self, query: str, **parameters):
            captured["query"] = query
            captured["parameters"] = parameters
            return []

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute_read(self, callback):
            return callback(FakeTransaction())

    class FakeDriver:
        def session(self, *, database: str):
            captured["database"] = database
            return FakeSession()

    repository = object.__new__(Neo4jCalculationGraphRepository)
    repository.settings = SimpleNamespace(database="neo4j")
    repository.driver = FakeDriver()

    result = repository.get_impacted_nodes(
        "GRAPH-1",
        "CON-005",
        "contract:CON-005:payment_terms",
        max_depth=4,
    )

    assert result == []
    assert (
        ":INPUT_TO|EVALUATED_BY|MATCHES_PRODUCT|INFORMS*1..4"
        in str(captured["query"])
    )
    assert captured["parameters"] == {
        "graph_id": "GRAPH-1",
        "scope_id": "CON-005",
        "changed_key": "contract:CON-005:payment_terms",
    }


def test_neo4j_cleanup_only_targets_calculation_graph_labels() -> None:
    captured: list[str] = []

    class CountRecord(dict):
        pass

    class CountResult:
        def single(self):
            return CountRecord(graphs=3, nodes=17)

    class ConsumeResult:
        def consume(self):
            return None

    class FakeTransaction:
        def run(self, query: str, **_parameters):
            normalized = " ".join(query.split())
            captured.append(normalized)
            if "RETURN count(DISTINCT graph)" in normalized:
                return CountResult()
            return ConsumeResult()

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute_write(self, callback):
            return callback(FakeTransaction())

    class FakeDriver:
        def session(self, *, database: str):
            assert database == "neo4j"
            return FakeSession()

    repository = object.__new__(Neo4jCalculationGraphRepository)
    repository.settings = SimpleNamespace(database="neo4j")
    repository.driver = FakeDriver()

    result = repository.delete_all_graphs()

    assert result == {"graphs": 3, "nodes": 17}
    assert any("MATCH (node:CalculationNode) DETACH DELETE node" == q for q in captured)
    assert any("MATCH (graph:CalculationGraph) DETACH DELETE graph" == q for q in captured)
    assert all("MATCH (n) DETACH DELETE n" not in q for q in captured)
