"""Deterministic financing-cost scenarios for the Decision Agent."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any


_MONEY_QUANTUM = Decimal("0.01")


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _money(value: Decimal) -> float:
    return float(value.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP))


def resolve_margin_basis(
    contract_financials: dict[str, Any],
) -> tuple[Decimal | None, str]:
    """Prefer full-contract expected margin and preserve narrower order scope."""
    expected_margin = _decimal(
        contract_financials.get("expected_gross_margin_amount")
    )
    if expected_margin is not None:
        return expected_margin, "EXPECTED_FULL_CONTRACT"

    order_allocation = contract_financials.get("order_allocation")
    if isinstance(order_allocation, dict):
        allocated_margin = _decimal(
            order_allocation.get("allocated_order_margin_amount")
        )
        if allocated_margin is not None:
            return allocated_margin, "ALLOCATED_ORDERS_ONLY"

    return None, "MISSING"


def calculate_financing_economics(
    *,
    requested_amount: Any,
    annual_rate_or_fee: Any,
    processing_fee_rate: Any,
    margin_amount: Any,
    margin_scope: str,
) -> dict[str, Any]:
    """Calculate one comparable, explicitly annualized financing scenario.

    The current product catalog does not provide an actual drawdown/repayment
    schedule. Therefore ``financing_cost`` uses a one-year full-drawdown basis
    plus a one-time processing fee. The basis is returned with every result so
    the LLM cannot present it as an exact contract-lifetime cost.
    """
    amount = _decimal(requested_amount)
    annual_rate = _decimal(annual_rate_or_fee)
    processing_rate = _decimal(processing_fee_rate)
    margin = _decimal(margin_amount)

    if amount is None:
        raise ValueError("requested_amount is required for financing economics")
    if annual_rate is None:
        raise ValueError("annual_rate_or_fee is required for financing economics")
    if processing_rate is None:
        raise ValueError("processing_fee_rate is required for financing economics")
    if amount < 0 or annual_rate < 0 or processing_rate < 0:
        raise ValueError("financing inputs must be non-negative")

    annual_rate_cost = amount * annual_rate
    processing_fee = amount * processing_rate
    financing_cost = annual_rate_cost + processing_fee
    net_margin = margin - financing_cost if margin is not None else None

    return {
        "calculation_status": "COMPLETE",
        "requested_amount": _money(amount),
        "annual_rate_or_fee": float(annual_rate),
        "processing_fee_rate": float(processing_rate),
        "annual_rate_or_fee_amount": _money(annual_rate_cost),
        "processing_fee": _money(processing_fee),
        "financing_cost": _money(financing_cost),
        "cost_basis": "ONE_YEAR_FULL_DRAWDOWN_PLUS_ONE_TIME_PROCESSING_FEE",
        "margin_amount": _money(margin) if margin is not None else None,
        "margin_scope": margin_scope,
        "net_margin_after_financing": (
            _money(net_margin) if net_margin is not None else None
        ),
        "net_margin_status": (
            "UNKNOWN"
            if net_margin is None
            else "POSITIVE"
            if net_margin > 0
            else "ZERO"
            if net_margin == 0
            else "NEGATIVE"
        ),
    }


def build_product_financing_scenarios(
    *,
    requested_amount: Any,
    contract_financials: dict[str, Any],
    products: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build one deterministic cost/margin comparison per catalog product."""
    if _decimal(requested_amount) is None:
        return []

    margin_amount, margin_scope = resolve_margin_basis(contract_financials)
    scenarios: list[dict[str, Any]] = []
    for product in products:
        economics = calculate_financing_economics(
            requested_amount=requested_amount,
            annual_rate_or_fee=product.get("annual_rate_or_fee"),
            processing_fee_rate=product.get("processing_fee_rate"),
            margin_amount=margin_amount,
            margin_scope=margin_scope,
        )
        scenarios.append(
            {
                "bank_product_id": str(product["bank_product_id"]),
                "product_name": str(product["product_name"]),
                **economics,
            }
        )
    return scenarios


__all__ = [
    "build_product_financing_scenarios",
    "calculate_financing_economics",
    "resolve_margin_basis",
]
