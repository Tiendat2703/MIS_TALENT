"""Read-only contract baseline assembly for Planner context."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from app.schema.plannerAgent import (
    PlannerContractBaseline,
    PlannerFundingBaseline,
    PlannerInvoiceBaseline,
    PlannerOrderBaseline,
)
from app.service.planner.errors import PlannerContractNotFoundError

QueryFunction = Callable[..., list[dict[str, Any]] | None]
CreditProfileLoader = Callable[..., dict[str, Any]]


def _as_float(value: Any) -> float | None:
    return float(value) if value is not None else None


def load_contract_baseline(
    contract_id: str,
    *,
    query: QueryFunction,
    load_credit_profiles: CreditProfileLoader,
) -> PlannerContractBaseline:
    """Read a compact baseline without changing master data."""

    with ThreadPoolExecutor(
        max_workers=4,
        thread_name_prefix="planner-baseline",
    ) as executor:
        contract_future = executor.submit(
            query,
            """
            SELECT contract_id, customer_id, description,
                   start_date, end_date, status, contract_value, gross_margin,
                   payment_terms
            FROM public.contract
            WHERE contract_id = %s
            """,
            (contract_id,),
        )
        orders_future = executor.submit(
            query,
            """
            SELECT order_id, due_date, status, order_revenue, estimated_cost
            FROM public.orders
            WHERE contract_id = %s
            ORDER BY due_date NULLS LAST, order_id
            """,
            (contract_id,),
        )
        invoices_future = executor.submit(
            query,
            """
            SELECT i.invoice_id, i.order_id, i.due_date, i.status,
                   i.invoice_amount, i.paid_date
            FROM public.invoice AS i
            INNER JOIN public.orders AS o ON o.order_id = i.order_id
            WHERE o.contract_id = %s
            ORDER BY i.due_date NULLS LAST, i.invoice_id
            """,
            (contract_id,),
        )
        credit_future = executor.submit(
            load_credit_profiles,
            [contract_id],
        )

        contract_rows = contract_future.result() or []
        order_rows = orders_future.result() or []
        invoice_rows = invoices_future.result() or []
        credit_profiles = credit_future.result()

    if not contract_rows:
        raise PlannerContractNotFoundError(contract_id)

    credit_profile = credit_profiles.get(contract_id)
    funding_requests = []
    if credit_profile is not None:
        funding_requests.append(
            PlannerFundingBaseline(
                credit_case_id=credit_profile.credit_case_id,
                request_type=credit_profile.request_type,
                requested_amount=_as_float(credit_profile.requested_amount),
                tenor=credit_profile.tenor,
                collateral_or_basis=credit_profile.collateral_or_basis,
                approval_status=credit_profile.approval_status,
            )
        )

    contract = contract_rows[0]
    return PlannerContractBaseline(
        contract_id=str(contract["contract_id"]),
        description=contract.get("description"),
        customer_id=contract.get("customer_id"),
        start_date=contract.get("start_date"),
        end_date=contract.get("end_date"),
        status=contract.get("status"),
        contract_value=_as_float(contract.get("contract_value")),
        gross_margin=_as_float(contract.get("gross_margin")),
        payment_terms=contract.get("payment_terms"),
        orders=[
            PlannerOrderBaseline(
                order_id=str(row["order_id"]),
                due_date=row.get("due_date"),
                status=row.get("status"),
                order_revenue=_as_float(row.get("order_revenue")),
                estimated_cost=_as_float(row.get("estimated_cost")),
            )
            for row in order_rows
        ],
        invoices=[
            PlannerInvoiceBaseline(
                invoice_id=str(row["invoice_id"]),
                order_id=str(row["order_id"]),
                due_date=row.get("due_date"),
                status=row.get("status"),
                invoice_amount=_as_float(row.get("invoice_amount")),
                paid_date=row.get("paid_date"),
            )
            for row in invoice_rows
        ],
        funding_requests=funding_requests,
    )


__all__ = ["load_contract_baseline"]
