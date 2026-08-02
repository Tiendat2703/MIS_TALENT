"""Neo4j persistence and impact retrieval for calculation graph packs."""

from __future__ import annotations

import json
import os
import ssl
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.schema.calculation_graph import (
    CalculationGraphNode,
    CalculationGraphPack,
    CalculationNodeType,
    CalculationRelationType,
)

_APP_DIR = Path(__file__).resolve().parents[1]
_WORKSPACE_DIR = _APP_DIR.parent

# Resolve configuration independently of the process working directory.
# Explicit shell variables keep precedence over project-local env files.
load_dotenv(_APP_DIR / ".env", override=False)
load_dotenv(_WORKSPACE_DIR / ".env", override=False)


def _configure_default_ca_bundle() -> None:
    """Use the platform CA bundle when this Python install has no default."""

    if os.getenv("SSL_CERT_FILE") or ssl.get_default_verify_paths().cafile:
        return
    system_ca_bundle = Path("/etc/ssl/cert.pem")
    if system_ca_bundle.is_file():
        os.environ["SSL_CERT_FILE"] = str(system_ca_bundle)


@dataclass(frozen=True)
class Neo4jSettings:
    uri: str
    username: str
    password: str
    database: str = "neo4j"

    @classmethod
    def from_env(cls) -> "Neo4jSettings":
        required = {
            "uri": os.getenv("NEO4J_URI"),
            "username": os.getenv("NEO4J_USERNAME"),
            "password": os.getenv("NEO4J_PASSWORD"),
        }
        missing = [f"NEO4J_{key.upper()}" for key, value in required.items() if not value]
        if missing:
            raise RuntimeError(
                "Missing Neo4j configuration: " + ", ".join(sorted(missing))
            )
        return cls(
            uri=str(required["uri"]),
            username=str(required["username"]),
            password=str(required["password"]),
            database=os.getenv("NEO4J_DATABASE", "neo4j"),
        )


RELATION_QUERIES: dict[CalculationRelationType, str] = {
    relation: f"""
        UNWIND $edges AS row
        MATCH (source:CalculationNode {{node_id: row.from_node_id}})
        MATCH (target:CalculationNode {{node_id: row.to_node_id}})
        MERGE (source)-[rel:{relation.value} {{edge_id: row.edge_id}}]->(target)
        SET rel.graph_id = row.graph_id,
            rel.formula_id = row.formula_id,
            rel.source_stage = row.source_stage,
            rel.source_json_path = row.source_json_path
    """
    for relation in CalculationRelationType
}

NODE_TYPE_LABELS: dict[CalculationNodeType, str] = {
    CalculationNodeType.PORTFOLIO: "Portfolio",
    CalculationNodeType.CONTRACT: "Contract",
    CalculationNodeType.INPUT: "TeamInput",
    CalculationNodeType.METRIC: "Metric",
    CalculationNodeType.EVIDENCE: "Evidence",
    CalculationNodeType.RISK_RULE: "RiskRule",
    CalculationNodeType.BANK_PRODUCT: "BankProduct",
    CalculationNodeType.DECISION: "Decision",
}


def _display_label(node: CalculationGraphNode) -> str:
    if node.node_type is CalculationNodeType.PORTFOLIO:
        return f"Portfolio {node.scope_id}"
    if node.node_type is CalculationNodeType.CONTRACT:
        return f"Contract {node.scope_id}"
    if node.node_type is CalculationNodeType.INPUT:
        return node.display_name
    if node.node_type is CalculationNodeType.METRIC:
        return node.display_name
    if node.node_type is CalculationNodeType.EVIDENCE:
        return node.display_name
    if node.node_type is CalculationNodeType.BANK_PRODUCT:
        return node.display_name

    details = node.value_json if isinstance(node.value_json, dict) else {}
    if node.node_type is CalculationNodeType.RISK_RULE:
        status_value = str(details.get("status") or "").upper()
        status = {
            "TRIGGERED": "Kích hoạt",
            "NOT_TRIGGERED": "Không kích hoạt",
            "NOT_APPLICABLE": "Không áp dụng",
            "INSUFFICIENT_EVIDENCE": "Thiếu bằng chứng",
            "RULE_CONFIGURATION_ERROR": "Lỗi cấu hình",
            "RULE_INACTIVE": "Không hoạt động",
        }.get(status_value, status_value.replace("_", " ").title())
        return f"{node.display_name} · {status}" if status else node.display_name
    if node.node_type is CalculationNodeType.DECISION:
        status = str(details.get("decision_status") or "").replace("_", " ").title()
        base = f"Decision {node.scope_id}"
        return f"{base} · {status}" if status else base
    return node.display_name


class Neo4jCalculationGraphRepository:
    def __init__(self, settings: Neo4jSettings):
        try:
            from neo4j import GraphDatabase
        except ImportError as exc:
            raise RuntimeError(
                "Neo4j driver is not installed; install requirements.txt"
            ) from exc
        _configure_default_ca_bundle()
        self.settings = settings
        self.driver = GraphDatabase.driver(
            settings.uri,
            auth=(settings.username, settings.password),
        )

    def close(self) -> None:
        self.driver.close()

    def __enter__(self) -> "Neo4jCalculationGraphRepository":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def verify_connectivity(self) -> None:
        self.driver.verify_connectivity()

    def ensure_schema(self) -> None:
        statements = (
            """
            CREATE CONSTRAINT calculation_graph_id IF NOT EXISTS
            FOR (graph:CalculationGraph) REQUIRE graph.graph_id IS UNIQUE
            """,
            """
            CREATE CONSTRAINT calculation_node_id IF NOT EXISTS
            FOR (node:CalculationNode) REQUIRE node.node_id IS UNIQUE
            """,
            """
            CREATE INDEX calculation_node_lookup IF NOT EXISTS
            FOR (node:CalculationNode)
            ON (node.graph_id, node.scope_type, node.scope_id, node.canonical_key)
            """,
        )
        with self.driver.session(database=self.settings.database) as session:
            for statement in statements:
                session.run(statement).consume()

    def delete_all_graphs(self) -> dict[str, int]:
        """Delete only calculation-graph roots and nodes managed by this app."""

        def delete(tx: Any) -> dict[str, int]:
            counts = tx.run(
                """
                MATCH (graph:CalculationGraph)
                OPTIONAL MATCH (graph)-[:CONTAINS]->(node:CalculationNode)
                RETURN count(DISTINCT graph) AS graphs,
                       count(DISTINCT node) AS nodes
                """
            ).single()
            graph_count = int(counts["graphs"]) if counts is not None else 0
            node_count = int(counts["nodes"]) if counts is not None else 0
            tx.run("MATCH (node:CalculationNode) DETACH DELETE node").consume()
            tx.run("MATCH (graph:CalculationGraph) DETACH DELETE graph").consume()
            return {"graphs": graph_count, "nodes": node_count}

        with self.driver.session(database=self.settings.database) as session:
            return session.execute_write(delete)

    def summarize_graphs(self) -> dict[str, Any]:
        """Return the exact app-owned graph roots targeted by bulk cleanup."""

        query = """
            MATCH (graph:CalculationGraph)
            OPTIONAL MATCH (graph)-[:CONTAINS]->(node:CalculationNode)
            RETURN graph.graph_id AS graph_id,
                   graph.baseline_session_id AS baseline_session_id,
                   graph.status AS status,
                   count(DISTINCT node) AS nodes
            ORDER BY graph.graph_id
        """
        with self.driver.session(database=self.settings.database) as session:
            rows = session.execute_read(
                lambda tx: [record.data() for record in tx.run(query)]
            )
        return {
            "graph_count": len(rows),
            "node_count": sum(int(row.get("nodes") or 0) for row in rows),
            "graphs": rows,
        }

    def write_graph(self, pack: CalculationGraphPack) -> dict[str, Any]:
        grouped_edges: dict[CalculationRelationType, list[dict[str, Any]]] = defaultdict(list)
        for edge in pack.edges:
            grouped_edges[edge.relation_type].append(
                edge.model_dump(mode="json")
            )

        node_rows = []
        for node in pack.nodes:
            row = node.model_dump(mode="json", exclude={"value_json"})
            row["display_label"] = _display_label(node)
            row["value_json"] = json.dumps(
                node.value_json,
                ensure_ascii=False,
                sort_keys=True,
            )
            node_rows.append(row)
        pack_node_ids = [node.node_id for node in pack.nodes]
        pack_edge_ids = [edge.edge_id for edge in pack.edges]

        def write(tx: Any) -> None:
            tx.run(
                """
                MERGE (graph:CalculationGraph {graph_id: $graph_id})
                SET graph.schema_version = $schema_version,
                    graph.baseline_session_id = $baseline_session_id,
                    graph.status = 'BUILDING',
                    graph.updated_at = datetime()
                """,
                graph_id=pack.graph_id,
                schema_version=pack.schema_version,
                baseline_session_id=pack.baseline_session_id,
            ).consume()
            tx.run(
                """
                MATCH ()-[rel]->()
                WHERE rel.graph_id = $graph_id
                  AND NOT rel.edge_id IN $edge_ids
                DELETE rel
                """,
                graph_id=pack.graph_id,
                edge_ids=pack_edge_ids,
            ).consume()
            tx.run(
                """
                MATCH (graph:CalculationGraph {graph_id: $graph_id})
                      -[:CONTAINS]->(node:CalculationNode)
                WHERE NOT node.node_id IN $node_ids
                DETACH DELETE node
                """,
                graph_id=pack.graph_id,
                node_ids=pack_node_ids,
            ).consume()
            tx.run(
                """
                UNWIND $nodes AS row
                MERGE (node:CalculationNode {node_id: row.node_id})
                SET node.graph_id = row.graph_id,
                    node.baseline_session_id = row.baseline_session_id,
                    node.node_type = row.node_type,
                    node.canonical_key = row.canonical_key,
                    node.display_name = row.display_name,
                    node.display_label = row.display_label,
                    node.scope_type = row.scope_type,
                    node.scope_id = row.scope_id,
                    node.contract_id = row.contract_id,
                    node.value_json = row.value_json,
                    node.unit = row.unit,
                    node.formula_id = row.formula_id,
                    node.owner_agent = row.owner_agent,
                    node.calculator = row.calculator,
                    node.source_stage = row.source_stage,
                    node.source_json_path = row.source_json_path
                WITH node
                MATCH (graph:CalculationGraph {graph_id: $graph_id})
                MERGE (graph)-[:CONTAINS]->(node)
                """,
                graph_id=pack.graph_id,
                nodes=node_rows,
            ).consume()
            for node_type, label in NODE_TYPE_LABELS.items():
                typed_node_ids = [
                    node.node_id
                    for node in pack.nodes
                    if node.node_type is node_type
                ]
                if not typed_node_ids:
                    continue
                tx.run(
                    f"""
                    UNWIND $node_ids AS node_id
                    MATCH (node:CalculationNode {{node_id: node_id}})
                    SET node:{label}
                    """,
                    node_ids=typed_node_ids,
                ).consume()
            for relation, edge_rows in grouped_edges.items():
                tx.run(RELATION_QUERIES[relation], edges=edge_rows).consume()
            tx.run(
                """
                MATCH (graph:CalculationGraph {graph_id: $graph_id})
                SET graph.status = 'ACTIVE',
                    graph.activated_at = coalesce(graph.activated_at, datetime()),
                    graph.updated_at = datetime()
                """,
                graph_id=pack.graph_id,
            ).consume()

        with self.driver.session(database=self.settings.database) as session:
            session.execute_write(write)
        return {
            "graph_id": pack.graph_id,
            "status": "ACTIVE",
            "nodes": len(pack.nodes),
            "edges": len(pack.edges),
        }

    def get_impacted_nodes(
        self,
        graph_id: str,
        scope_id: str,
        changed_key: str,
        *,
        max_depth: int = 6,
    ) -> list[dict[str, Any]]:
        if not 1 <= max_depth <= 12:
            raise ValueError("max_depth must be between 1 and 12")
        # Cypher does not parameterize variable-length bounds, so the bound is
        # validated above before it is interpolated.
        query = f"""
            MATCH (seed:CalculationNode {{
                graph_id: $graph_id,
                scope_id: $scope_id,
                canonical_key: $changed_key
            }})
            MATCH path = (seed)-[
                :INPUT_TO|EVALUATED_BY|MATCHES_PRODUCT|INFORMS*1..{max_depth}
            ]->(affected:CalculationNode)
            WHERE all(node IN nodes(path) WHERE node.graph_id = $graph_id)
            WITH affected, min(length(path)) AS depth
            RETURN affected.node_id AS node_id,
                   affected.node_type AS node_type,
                   affected.scope_type AS scope_type,
                   affected.scope_id AS scope_id,
                   affected.canonical_key AS canonical_key,
                   affected.formula_id AS formula_id,
                   affected.owner_agent AS owner_agent,
                   affected.calculator AS calculator,
                   depth
            ORDER BY depth, node_id
        """
        with self.driver.session(database=self.settings.database) as session:
            result = session.execute_read(
                lambda tx: [
                    record.data()
                    for record in tx.run(
                        query,
                        graph_id=graph_id,
                        scope_id=scope_id,
                        changed_key=changed_key,
                    )
                ]
            )
        return result


__all__ = [
    "Neo4jCalculationGraphRepository",
    "Neo4jSettings",
]
