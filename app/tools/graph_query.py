"""Finance-safe tool for dependency lookup in the calculation graph.

The tool never applies a change and never calculates a financial value. It
only returns nodes that depend on one exact canonical graph key.
"""

from __future__ import annotations

from agents import function_tool

from app.service.calculation_graph_service import query_calculation_graph


@function_tool
def query_graph_impact(
    graph_id: str,
    scope_id: str,
    changed_key: str,
    max_depth: int = 6,
) -> dict:
    """Return downstream nodes related to ``changed_key`` in one graph scope."""

    return query_calculation_graph(
        graph_id,
        changed_key,
        scope_id=scope_id,
        max_depth=max_depth,
    )


__all__ = ["query_graph_impact"]
