"""Application entry points for building and querying calculation graphs."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from app.database.context_store import PipelineContextRecord, load_pipeline_context
from app.database.neo4j_calculation_graph import (
    Neo4jCalculationGraphRepository,
    Neo4jSettings,
)
from app.schema.calculation_graph import (
    CalculationGraphPack,
    CalculationRelationType,
)
from app.service.calculation_graph_parser import CalculationGraphParser


_IMPACT_RELATIONS = {
    CalculationRelationType.INPUT_TO,
    CalculationRelationType.EVALUATED_BY,
    CalculationRelationType.MATCHES_PRODUCT,
    CalculationRelationType.INFORMS,
}

_MARGIN_KEYS = {
    "allocated_order_cost",
    "allocated_order_margin_amount",
    "allocated_order_margin_rate",
    "portfolio_cost",
    "portfolio_margin_amount",
    "portfolio_margin_pct",
}

_LIQUIDITY_KEYS = {
    "direct_cost",
    "expected_cash_in",
    "expected_cash_out",
    "projected_closing_cash",
    "reserve_gap",
    "maximum_reserve_gap",
    "funding_need",
}

_PAYMENT_TERMS_KEYS = {
    "payment_terms",
    "funding_need_status",
    "requested_amount",
}


def _calculator_for_key(canonical_key: str) -> str | None:
    leaf = canonical_key.rsplit(":", 1)[-1]
    if leaf == "estimated_cost" or leaf in _MARGIN_KEYS:
        return "margin_analysis"
    if leaf in _LIQUIDITY_KEYS:
        return "liquidity_funding"
    if leaf in _PAYMENT_TERMS_KEYS:
        return "payment_terms_mapping"
    return None


def _context_value(context: Any, field: str) -> Any:
    if isinstance(context, Mapping):
        return context.get(field)
    return getattr(context, field, None)


def _pack_payload(value: Any, pack_name: str) -> dict[str, Any]:
    """Return one context pack as a detached JSON-compatible mapping."""

    if isinstance(value, Mapping):
        return deepcopy(dict(value))
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        payload = model_dump(mode="json")
        if isinstance(payload, dict):
            return payload
    raise TypeError(f"{pack_name} must be a model or object")


def _stage_payload(
    session_id: int,
    stage: str,
    response: dict[str, Any],
    *,
    baseline_inputs: Any = None,
    baseline_metadata: Any = None,
) -> dict[str, Any]:
    """Adapt a persisted context pack to CalculationGraphParser's stage API."""

    payload: dict[str, Any] = {
        "session_id": session_id,
        "stage": stage,
        "response": response,
    }
    if isinstance(baseline_inputs, Mapping):
        payload["baseline_inputs"] = deepcopy(dict(baseline_inputs))
    if isinstance(baseline_metadata, Mapping):
        payload["baseline_metadata"] = deepcopy(dict(baseline_metadata))
    return payload


def parse_calculation_graph_from_context(
    context: PipelineContextRecord | Mapping[str, Any],
    *,
    contract_id: str | None = None,
    graph_id: str | None = None,
) -> CalculationGraphPack:
    """Build a graph from the durable ``public.context`` handoff record.

    ``CalculationGraphParser`` deliberately retains its existing stage-envelope
    API so direct parser callers and historical fixtures remain compatible.
    This adapter makes the persisted Finance/Risk/Decision packs the graph's
    source of truth without consulting diagnostic ``LogsAgent`` rows.
    """

    raw_session_id = _context_value(context, "session_id")
    try:
        session_id = int(raw_session_id)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Pipeline context session_id must be a positive integer"
        ) from exc
    if session_id <= 0:
        raise ValueError("Pipeline context session_id must be a positive integer")

    raw_packs = {
        "finance_pack": _context_value(context, "finance_pack"),
        "risk_pack": _context_value(context, "risk_pack"),
        "decision_pack": _context_value(context, "decision_pack"),
    }
    missing = [name for name, payload in raw_packs.items() if payload is None]
    if missing:
        raise LookupError(
            f"Baseline context {session_id} is missing packs: {', '.join(missing)}"
        )

    finance_pack = _pack_payload(raw_packs["finance_pack"], "finance_pack")
    risk_pack = _pack_payload(raw_packs["risk_pack"], "risk_pack")
    decision_pack = _pack_payload(raw_packs["decision_pack"], "decision_pack")

    normalized_contract_id = (contract_id or "").strip()
    if normalized_contract_id:
        def contract_items(
            payload: dict[str, Any],
            collection: str,
            stage: str,
        ) -> list[dict[str, Any]]:
            items = payload.get(collection)
            if not isinstance(items, list):
                raise ValueError(f"{stage} pack is missing {collection}")
            selected = [
                deepcopy(item)
                for item in items
                if isinstance(item, Mapping)
                and str(item.get("contract_id") or "")
                == normalized_contract_id
            ]
            if len(selected) != 1:
                raise LookupError(
                    f"{stage} pack does not contain contract "
                    f"{normalized_contract_id}"
                )
            return selected

        finance_pack["contract_ids"] = [normalized_contract_id]
        finance_pack["packs"] = contract_items(
            finance_pack,
            "packs",
            "Finance",
        )
        risk_pack["contract_ids"] = [normalized_contract_id]
        risk_pack["packs"] = contract_items(risk_pack, "packs", "Risk")
        decision_pack["decisions"] = contract_items(
            decision_pack,
            "decisions",
            "Decision",
        )
        graph_id = graph_id or f"CALC-CONTRACT-{normalized_contract_id}"

    return CalculationGraphParser().parse(
        session_id,
        finance_log=_stage_payload(
            session_id,
            "finance",
            finance_pack,
            baseline_inputs=finance_pack.get("baseline_inputs"),
            baseline_metadata=finance_pack.get("baseline_metadata"),
        ),
        risk_log=_stage_payload(session_id, "risk", risk_pack),
        decision_log=_stage_payload(session_id, "decision", decision_pack),
        graph_id=graph_id,
    )


def parse_calculation_graph(session_id: int) -> CalculationGraphPack:
    """Load ``public.context`` and build its immutable dependency graph."""

    context = load_pipeline_context(session_id)
    loaded_session_id = _context_value(context, "session_id")
    if loaded_session_id != session_id:
        raise RuntimeError(
            "Loaded pipeline context does not match requested session: "
            f"requested={session_id}, loaded={loaded_session_id}"
        )
    return parse_calculation_graph_from_context(context)


def get_impacted_nodes_from_pack(
    pack: CalculationGraphPack,
    changed_key: str,
    *,
    scope_id: str | None = None,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Return the shortest dependency closure for one exact graph seed.

    This pure implementation is used by Crisis orchestration and tests. Neo4j
    remains the durable graph store, but applying a scenario does not become
    unavailable merely because a graph database connection is not present in
    the application process.
    """

    if not changed_key.strip():
        raise ValueError("changed_key must not be empty")
    if not 1 <= max_depth <= 12:
        raise ValueError("max_depth must be between 1 and 12")

    seeds = [
        node
        for node in pack.nodes
        if node.canonical_key == changed_key
        and (scope_id is None or node.scope_id == scope_id)
    ]
    if not seeds:
        scope_suffix = f", scope_id={scope_id}" if scope_id is not None else ""
        raise LookupError(
            f"Calculation graph seed not found: {changed_key}{scope_suffix}"
        )
    if len(seeds) > 1:
        candidate_scopes = sorted({node.scope_id for node in seeds})
        raise ValueError(
            "Calculation graph seed is ambiguous; provide scope_id. "
            f"candidate_scopes={candidate_scopes}"
        )

    seed = seeds[0]
    adjacency: dict[str, list[str]] = {}
    for edge in pack.edges:
        if edge.relation_type not in _IMPACT_RELATIONS:
            continue
        adjacency.setdefault(edge.from_node_id, []).append(edge.to_node_id)

    shortest_depth: dict[str, int] = {}
    queue: deque[tuple[str, int]] = deque([(seed.node_id, 0)])
    while queue:
        source_id, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for target_id in adjacency.get(source_id, []):
            next_depth = depth + 1
            previous = shortest_depth.get(target_id)
            if previous is not None and previous <= next_depth:
                continue
            shortest_depth[target_id] = next_depth
            queue.append((target_id, next_depth))

    impacted = [
        {
            "node_id": node.node_id,
            "node_type": node.node_type.value,
            "scope_type": node.scope_type.value,
            "scope_id": node.scope_id,
            "canonical_key": node.canonical_key,
            "depth": shortest_depth[node.node_id],
            "formula_id": node.formula_id,
            "owner_agent": getattr(node, "owner_agent", None),
            "calculator": (
                getattr(node, "calculator", None)
                or _calculator_for_key(node.canonical_key)
            ),
        }
        for node in pack.nodes
        if node.node_id in shortest_depth and node.node_id != seed.node_id
    ]
    impacted.sort(key=lambda item: (item["depth"], item["node_id"]))
    calculators = sorted(
        {
            str(item["calculator"])
            for item in impacted
            if item.get("calculator")
        }
    )

    return {
        "graph_id": pack.graph_id,
        "baseline_session_id": pack.baseline_session_id,
        "changed_node": {
            "node_id": seed.node_id,
            "node_type": seed.node_type.value,
            "scope_type": seed.scope_type.value,
            "scope_id": seed.scope_id,
            "canonical_key": seed.canonical_key,
            "value": seed.value_json,
            "unit": seed.unit,
        },
        "impacted_nodes": impacted,
        "required_calculators": calculators,
    }


def query_calculation_graph(
    graph_id: str,
    changed_key: str,
    *,
    scope_id: str,
    max_depth: int = 6,
    settings: Neo4jSettings | None = None,
) -> dict[str, Any]:
    """Query the durable Neo4j graph for downstream business dependencies."""

    with Neo4jCalculationGraphRepository(
        settings or Neo4jSettings.from_env()
    ) as repository:
        impacted = repository.get_impacted_nodes(
            graph_id,
            scope_id,
            changed_key,
            max_depth=max_depth,
        )
    for item in impacted:
        if not item.get("calculator"):
            item["calculator"] = _calculator_for_key(
                str(item.get("canonical_key") or "")
            )
    calculators = sorted(
        {
            str(item["calculator"])
            for item in impacted
            if item.get("calculator")
        }
    )
    return {
        "graph_id": graph_id,
        "changed_key": changed_key,
        "scope_id": scope_id,
        "impacted_nodes": impacted,
        "required_calculators": calculators,
    }


def write_calculation_graph(
    session_id: int,
    *,
    settings: Neo4jSettings | None = None,
) -> dict[str, Any]:
    pack = parse_calculation_graph(session_id)
    with Neo4jCalculationGraphRepository(
        settings or Neo4jSettings.from_env()
    ) as repository:
        repository.verify_connectivity()
        repository.ensure_schema()
        return repository.write_graph(pack)


def write_contract_calculation_graphs(
    session_id: int,
    *,
    settings: Neo4jSettings | None = None,
) -> dict[str, Any]:
    """Publish one stable Neo4j graph per contract after all packs exist."""

    context = load_pipeline_context(session_id)
    if context.risk_pack is None or context.decision_pack is None:
        raise LookupError(
            f"Baseline context {session_id} is not complete; graph publication "
            "requires Finance, Risk and Decision packs"
        )
    contract_ids = list(context.finance_pack.contract_ids)
    if not contract_ids:
        raise ValueError(f"Baseline context {session_id} has no contracts")

    packs = [
        parse_calculation_graph_from_context(
            context,
            contract_id=contract_id,
        )
        for contract_id in contract_ids
    ]
    results: list[dict[str, Any]] = []
    with Neo4jCalculationGraphRepository(
        settings or Neo4jSettings.from_env()
    ) as repository:
        repository.verify_connectivity()
        repository.ensure_schema()
        for contract_id, pack in zip(contract_ids, packs, strict=True):
            result = repository.write_graph(pack)
            result["contract_id"] = contract_id
            results.append(result)
    publication = {
        "session_id": session_id,
        "status": "ACTIVE",
        "graphs": results,
    }
    if len(results) == 1:
        publication.update(results[0])
    return publication


def clear_calculation_graphs(
    *,
    settings: Neo4jSettings | None = None,
) -> dict[str, Any]:
    """Remove all app-owned calculation graphs from Neo4j."""

    with Neo4jCalculationGraphRepository(
        settings or Neo4jSettings.from_env()
    ) as repository:
        repository.verify_connectivity()
        deleted = repository.delete_all_graphs()
    return {"status": "CLEARED", **deleted}


def summarize_calculation_graphs(
    *,
    settings: Neo4jSettings | None = None,
) -> dict[str, Any]:
    """List app-owned graph roots without mutating Neo4j."""

    with Neo4jCalculationGraphRepository(
        settings or Neo4jSettings.from_env()
    ) as repository:
        repository.verify_connectivity()
        return repository.summarize_graphs()


__all__ = [
    "get_impacted_nodes_from_pack",
    "parse_calculation_graph",
    "parse_calculation_graph_from_context",
    "query_calculation_graph",
    "clear_calculation_graphs",
    "summarize_calculation_graphs",
    "write_calculation_graph",
    "write_contract_calculation_graphs",
]


def _main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Parse three baseline agent logs into a calculation graph"
    )
    parser.add_argument("session_id", type=int, nargs="?")
    parser.add_argument(
        "--write-neo4j",
        action="store_true",
        help="Persist the parsed graph using NEO4J_* environment variables",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the complete CalculationGraphPack instead of a summary",
    )
    parser.add_argument(
        "--clear-neo4j",
        action="store_true",
        help="Delete all app-owned CalculationGraph/CalculationNode data",
    )
    parser.add_argument(
        "--inspect-neo4j",
        action="store_true",
        help="List app-owned calculation graphs without changing them",
    )
    args = parser.parse_args()

    if args.inspect_neo4j:
        print(summarize_calculation_graphs())
        return
    if args.clear_neo4j:
        print(clear_calculation_graphs())
        return
    if args.session_id is None:
        parser.error("session_id is required unless --clear-neo4j is used")
    pack = parse_calculation_graph(args.session_id)
    if args.write_neo4j:
        print(write_calculation_graph(args.session_id))
        return
    if args.json:
        print(pack.model_dump_json(indent=2))
        return
    print(
        {
            "graph_id": pack.graph_id,
            "baseline_session_id": pack.baseline_session_id,
            "nodes": len(pack.nodes),
            "edges": len(pack.edges),
            "node_types": dict(
                Counter(node.node_type.value for node in pack.nodes)
            ),
            "relation_types": dict(
                Counter(edge.relation_type.value for edge in pack.edges)
            ),
        }
    )


if __name__ == "__main__":
    _main()
