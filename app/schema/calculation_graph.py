"""Strict contracts for the baseline calculation graph.

The graph describes business dependencies, not agent execution.  Values belong
to one immutable baseline session so a later crisis run can compare or override
them without mutating the baseline.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import Field, model_validator

from app.schema.handoff_packs import StrictModel

class CrisisField(str, Enum):
    DEADLINE = "deadline_change"
    COST = "cost_change"
    PAYMENT = "payment_change"
    FINANCE_CONDITION = "finance_condition_change"
    SCOPE = "scope_change"


class ChangeOperation(str, Enum):
    SET = "SET"
    ADD = "ADD"
    SUBTRACT = "SUBTRACT"
    INCREASE_PERCENT = "INCREASE_PERCENT"
    DECREASE_PERCENT = "DECREASE_PERCENT"
    SHIFT_DATE = "SHIFT_DATE"
    REPLACE = "REPLACE"


class CrisisChangeInput(StrictModel):
    """Một thay đổi đã được parse, chưa resolve calculation graph."""

    change_id: str = Field(min_length=1)
    crisis_field: CrisisField
    source_text: str = Field(min_length=1)

    operation: ChangeOperation
    value: str | int | float

    # Chỉ là đơn vị parser đọc được từ Crisis Card.
    unit: str | None = None

    parse_confidence: float = Field(ge=0, le=1)


class CrisisGraphInput(StrictModel):

    graph_id: str = Field(min_length=1)
    contract_id: str = Field(min_length=1)

    changes: list[CrisisChangeInput] = Field(min_length=1)
    max_depth: int = Field(default=6, ge=1, le=12)


class CalculationNodeType(str, Enum):
    PORTFOLIO = "PORTFOLIO"
    CONTRACT = "CONTRACT"
    INPUT = "INPUT"
    METRIC = "METRIC"
    EVIDENCE = "EVIDENCE"
    RISK_RULE = "RISK_RULE"
    BANK_PRODUCT = "BANK_PRODUCT"
    DECISION = "DECISION"


class CalculationScopeType(str, Enum):
    PORTFOLIO = "PORTFOLIO"
    CONTRACT = "CONTRACT"


class CalculationRelationType(str, Enum):
    BELONGS_TO = "BELONGS_TO"
    HAS_INPUT = "HAS_INPUT"
    HAS_METRIC = "HAS_METRIC"
    INPUT_TO = "INPUT_TO"
    EVALUATED_BY = "EVALUATED_BY"
    EXPLAINS = "EXPLAINS"
    MATCHES_PRODUCT = "MATCHES_PRODUCT"
    INFORMS = "INFORMS"
    HAS_DECISION = "HAS_DECISION"


class CalculationGraphNode(StrictModel):
    node_id: str = Field(min_length=1)
    graph_id: str = Field(min_length=1)
    baseline_session_id: int = Field(gt=0)
    node_type: CalculationNodeType
    canonical_key: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    scope_type: CalculationScopeType
    scope_id: str = Field(min_length=1)
    contract_id: str | None = None
    value_json: Any = None
    unit: str | None = None
    formula_id: str | None = None
    owner_agent: str | None = None
    calculator: str | None = None
    source_stage: str | None = None
    source_json_path: str | None = None


class CalculationGraphEdge(StrictModel):
    edge_id: str = Field(min_length=1)
    graph_id: str = Field(min_length=1)
    from_node_id: str = Field(min_length=1)
    to_node_id: str = Field(min_length=1)
    relation_type: CalculationRelationType
    formula_id: str | None = None
    source_stage: str | None = None
    source_json_path: str | None = None


class CalculationGraphPack(StrictModel):
    graph_id: str = Field(min_length=1)
    schema_version: str = "1.0"
    baseline_session_id: int = Field(gt=0)
    status: str = "BUILDING"
    nodes: list[CalculationGraphNode] = Field(min_length=1)
    edges: list[CalculationGraphEdge] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_topology(self) -> "CalculationGraphPack":
        node_ids = [node.node_id for node in self.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("Calculation graph contains duplicate node_id values")

        edge_ids = [edge.edge_id for edge in self.edges]
        if len(edge_ids) != len(set(edge_ids)):
            raise ValueError("Calculation graph contains duplicate edge_id values")

        known_nodes = set(node_ids)
        for node in self.nodes:
            if node.graph_id != self.graph_id:
                raise ValueError(f"Node {node.node_id} belongs to another graph")
            if node.baseline_session_id != self.baseline_session_id:
                raise ValueError(
                    f"Node {node.node_id} belongs to another baseline session"
                )
        for edge in self.edges:
            if edge.graph_id != self.graph_id:
                raise ValueError(f"Edge {edge.edge_id} belongs to another graph")
            if edge.from_node_id not in known_nodes:
                raise ValueError(
                    f"Edge {edge.edge_id} has an unknown source node"
                )
            if edge.to_node_id not in known_nodes:
                raise ValueError(
                    f"Edge {edge.edge_id} has an unknown target node"
                )
            if edge.from_node_id == edge.to_node_id:
                raise ValueError(f"Edge {edge.edge_id} cannot be a self-loop")
        return self


__all__ = [
    "CalculationGraphEdge",
    "CalculationGraphNode",
    "CalculationGraphPack",
    "CalculationNodeType",
    "CalculationRelationType",
    "CalculationScopeType",
    "ChangeOperation",
    "CrisisChangeInput",
    "CrisisField",
    "CrisisGraphInput",
]
