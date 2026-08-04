"""A Crisis scenario must not make a Critical transaction finding disappear.

Risk scores RR-001 from ``08_BANK_TXN``. A baseline run reads that table from
the database, but a Crisis run rebuilds Risk evidence from
``finance_pack.baseline_inputs`` alone. While the snapshot omitted ``bank_txn``,
``_risk_source_from_run_data`` produced an empty portfolio list, so sessions 114
and 115 both turned RR-001 from TRIGGERED into NOT_APPLICABLE and dropped
``portfolio_transaction_approval_required`` from True to False. A crisis must
never remove a human-approval requirement.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.tools import writeLogs
from app.tools.pipeline import _risk_source_from_run_data


SUSPICIOUS_TXN = {
    "txn_id": "TXN-007",
    "txn_date": "2026-06-11",
    "bank": "VietinBank",
    "account_id": "OPC_MAIN",
    "direction": "Debit",
    "description": "Unknown ecommerce charge retry at 02:17",
    "amount": -92_000_000,
    "counterparty_id": "UNK-ECOM",
    "txn_status": "Suspicious",
    "transaction_risk_score": 91,
    # A column Risk never scores; the projection must drop it.
    "internal_note": "not part of the governed snapshot",
}


def _finance_data() -> dict:
    return {
        "profile": {"company_id": "OPC-001", "target_gross_margin": 0.28},
        "contracts": [{
            "contract_id": "CON-004",
            "contract_value": 4_200_000_000,
            "start_date": "2026-06-01",
            "end_date": "2027-03-31",
            "status": "Pending expansion",
            "payment_terms": "Performance bond required",
        }],
        "orders": [{
            "order_id": "ORD-005",
            "contract_id": "CON-004",
            "service_id": "SVC-004",
            "order_date": "2026-06-18",
            "due_date": "2026-08-30",
            "status": "Pending approval",
            "order_revenue": 1_600_000_000,
            "estimated_cost": 1_216_000_000,
        }],
        "invoices": [],
        "bank_txn": [SUSPICIOUS_TXN],
        "cashflow": [{
            "month": "2026-06",
            "expected_cash_in": 428_000_000,
            "expected_cash_out": 610_000_000,
            "direct_cost": 420_000_000,
            "opex": 122_000_000,
            "cash_reserve_minimum": 550_000_000,
            "projected_closing_cash": -160_000_000,
        }],
        "invoice_reference_date": "2026-08-02",
    }


class _Pack:
    """The two attributes the Risk source adapter reads."""

    contract_id = "CON-004"
    source_record_ids: tuple[str, ...] = ()


def _snapshot() -> dict:
    return writeLogs.build_finance_baseline_snapshot(_finance_data())


def test_the_snapshot_carries_the_transaction_risk_score():
    baseline = _snapshot()["baseline_inputs"]
    assert baseline["bank_txn"] == [{
        "txn_id": "TXN-007",
        "txn_date": "2026-06-11",
        "bank": "VietinBank",
        "account_id": "OPC_MAIN",
        "direction": "Debit",
        "description": "Unknown ecommerce charge retry at 02:17",
        "amount": -92_000_000,
        "counterparty_id": "UNK-ECOM",
        "txn_status": "Suspicious",
        "transaction_risk_score": 91,
    }]


def test_a_crisis_replay_still_sees_the_portfolio_transaction():
    """This is the assertion sessions 114 and 115 would have failed."""
    baseline = _snapshot()["baseline_inputs"]
    evidence = _risk_source_from_run_data(baseline, _Pack(), date(2026, 8, 2))

    assert len(evidence["portfolio_bank_transactions"]) == 1
    assert evidence["portfolio_bank_transactions"][0].transaction_risk_score == 91


def test_the_snapshot_verifies_as_v3():
    snapshot = _snapshot()
    assert snapshot["baseline_metadata"]["schema_version"] == "finance-baseline-v3"
    assert writeLogs.verify_finance_baseline_snapshot(snapshot)[
        "schema_version"
    ] == "finance-baseline-v3"


def test_v3_rejects_a_snapshot_without_bank_txn():
    snapshot = _snapshot()
    del snapshot["baseline_inputs"]["bank_txn"]
    snapshot["baseline_metadata"]["source_snapshot_hash"] = (
        writeLogs.finance_baseline_hash(snapshot["baseline_inputs"])
    )
    with pytest.raises(ValueError, match="missing sections: bank_txn"):
        writeLogs.verify_finance_baseline_snapshot(snapshot)


def test_a_stored_v2_baseline_still_replays():
    """Sessions 114 and 115 were written before v3 and must stay loadable."""
    snapshot = _snapshot()
    del snapshot["baseline_inputs"]["bank_txn"]
    snapshot["baseline_metadata"].update({
        "schema_version": "finance-baseline-v2",
        "source_snapshot_hash": writeLogs.finance_baseline_hash(
            snapshot["baseline_inputs"]
        ),
    })
    assert writeLogs.verify_finance_baseline_snapshot(snapshot)[
        "schema_version"
    ] == "finance-baseline-v2"
