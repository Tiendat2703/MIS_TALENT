from __future__ import annotations

from app.tools.FinanceAgent.margin import analyze_margin


def test_order_margin_preserves_estimated_cost_field_name() -> None:
    result = analyze_margin(
        orders=[
            {
                "order_id": "ORD-007",
                "contract_id": "CON-005",
                "status": "Planned",
                "order_revenue": 800_000_000,
                "estimated_cost": 568_000_000,
            }
        ],
        contracts=[],
    )

    order_margin = result.by_order[0]
    assert order_margin["estimated_cost"] == 568_000_000
    assert "cost" not in order_margin
    assert result.portfolio_cost == 568_000_000
    assert result.by_contract[0]["cost"] == 568_000_000
