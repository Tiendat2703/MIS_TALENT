"""Run-local master-data overrides for one Crisis scenario.

A Crisis scenario must never mutate master data, yet Risk and Decision read
some rows straight from the database (``orders``, ``bank_product``) instead of
from the Finance snapshot they are handed.  A scenario therefore publishes its
own rows for the duration of the run: readers see the announced crisis values,
the tables keep their baseline values, and nothing leaks across runs because
the state lives in ``ContextVar`` objects.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from typing import Any, Iterator, Mapping, Sequence

_BANK_PRODUCTS: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "scenario_bank_products",
    default=None,
)
_ORDERS: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "scenario_orders",
    default=None,
)
_CONTRACTS: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "scenario_contracts",
    default=None,
)


def _rows(value: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not value:
        return None
    return [dict(row) for row in value]


@contextmanager
def _publish(
    variable: ContextVar[list[dict[str, Any]] | None],
    rows: Sequence[Mapping[str, Any]] | None,
) -> Iterator[None]:
    normalized = _rows(rows)
    if normalized is None:
        yield
        return
    token = variable.set(normalized)
    try:
        yield
    finally:
        variable.reset(token)


@contextmanager
def activate_scenario_overrides(
    *,
    bank_products: Sequence[Mapping[str, Any]] | None = None,
    orders: Sequence[Mapping[str, Any]] | None = None,
    contracts: Sequence[Mapping[str, Any]] | None = None,
) -> Iterator[None]:
    """Publish a scenario's rows to every reader inside this run."""

    with ExitStack() as stack:
        stack.enter_context(_publish(_BANK_PRODUCTS, bank_products))
        stack.enter_context(_publish(_ORDERS, orders))
        stack.enter_context(_publish(_CONTRACTS, contracts))
        yield


def active_bank_product_overrides() -> list[dict[str, Any]] | None:
    """Return the run-local bank catalog, or ``None`` outside a scenario."""

    rows = _BANK_PRODUCTS.get()
    return deepcopy(rows) if rows is not None else None


def active_order_overrides(
    contract_id: str | None = None,
) -> list[dict[str, Any]] | None:
    """Return the run-local orders, optionally narrowed to one contract."""

    rows = _ORDERS.get()
    if rows is None:
        return None
    selected = (
        rows
        if contract_id is None
        else [
            row
            for row in rows
            if str(row.get("contract_id") or "") == contract_id
        ]
    )
    return deepcopy(selected)


def active_contract_overrides() -> list[dict[str, Any]] | None:
    """Return the run-local contract rows, or ``None`` outside a scenario."""

    rows = _CONTRACTS.get()
    return deepcopy(rows) if rows is not None else None


__all__ = [
    "activate_scenario_overrides",
    "active_bank_product_overrides",
    "active_contract_overrides",
    "active_order_overrides",
]
