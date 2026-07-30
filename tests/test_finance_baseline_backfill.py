from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
import json

import pytest

from app.database import context_store
from app.schema.handoff_packs import FinanceBatchPack, FinanceFeaturePack
from app.tools.writeLogs import (
    build_finance_baseline_snapshot,
    verify_finance_baseline_snapshot,
)


class _Cursor:
    def __init__(self, responses: list[dict | None]) -> None:
        self.responses = list(responses)
        self.executions: list[tuple[str, tuple]] = []

    def execute(self, query: str, params: tuple) -> None:
        self.executions.append((query, params))

    def fetchone(self):
        return self.responses.pop(0)


def _transaction(cursor: _Cursor):
    @contextmanager
    def transaction():
        yield cursor

    return transaction


def _legacy_pack() -> FinanceBatchPack:
    return FinanceBatchPack(
        contract_ids=["CON-005"],
        packs=[
            FinanceFeaturePack(
                case_id="CASE-CON-005",
                contract_id="CON-005",
                company_id="OPC-001",
                generated_at=datetime.now(UTC),
                handoff_summary="Legacy Finance run.",
            )
        ],
    )


def _snapshot() -> dict:
    return build_finance_baseline_snapshot({
        "source": "database",
        "scenario": None,
        "orders": [{
            "order_id": "ORD-007",
            "contract_id": "CON-005",
            "estimated_cost": 568_000_000,
        }],
        "cashflow": [{
            "month": "2026-06",
            "expected_cash_out": 610_000_000,
            "direct_cost": 420_000_000,
            "projected_closing_cash": -160_000_000,
            "cash_reserve_minimum": 550_000_000,
        }],
        "profile": {"target_gross_margin": 0.28},
    })


def test_backfill_finance_baseline_locks_and_updates_once(
    monkeypatch,
) -> None:
    cursor = _Cursor([
        {"finance_pack": _legacy_pack().model_dump_json()},
        {"session_id": 92},
    ])
    monkeypatch.setattr(
        context_store,
        "transaction_cursor",
        _transaction(cursor),
    )
    snapshot = _snapshot()
    snapshot["baseline_metadata"]["baseline_origin"] = (
        "BACKFILL_CURRENT_DATABASE"
    )

    saved = context_store.backfill_finance_baseline(
        92,
        baseline_inputs=snapshot["baseline_inputs"],
        baseline_metadata=snapshot["baseline_metadata"],
    )

    assert "FOR UPDATE" in cursor.executions[0][0]
    assert "SET finance_pack = %s::json" in cursor.executions[1][0]
    serialized, session_id = cursor.executions[1][1]
    assert session_id == 92
    persisted = json.loads(serialized)
    assert persisted["baseline_inputs"] == snapshot["baseline_inputs"]
    assert (
        persisted["baseline_metadata"]["baseline_origin"]
        == "BACKFILL_CURRENT_DATABASE"
    )
    assert saved.baseline_inputs == snapshot["baseline_inputs"]
    verify_finance_baseline_snapshot(saved.model_dump(mode="json"))


@pytest.mark.parametrize(
    ("existing_inputs", "existing_metadata"),
    [
        ({"orders": []}, {}),
        ({}, {"schema_version": "partial"}),
    ],
)
def test_backfill_never_overwrites_existing_or_partial_baseline(
    monkeypatch,
    existing_inputs,
    existing_metadata,
) -> None:
    legacy = _legacy_pack()
    legacy.baseline_inputs = existing_inputs
    legacy.baseline_metadata = existing_metadata
    cursor = _Cursor([{"finance_pack": legacy.model_dump_json()}])
    monkeypatch.setattr(
        context_store,
        "transaction_cursor",
        _transaction(cursor),
    )
    snapshot = _snapshot()

    with pytest.raises(ValueError, match="refusing to overwrite"):
        context_store.backfill_finance_baseline(
            92,
            baseline_inputs=snapshot["baseline_inputs"],
            baseline_metadata=snapshot["baseline_metadata"],
        )

    assert len(cursor.executions) == 1


def test_backfill_validates_hash_before_opening_transaction(
    monkeypatch,
) -> None:
    snapshot = _snapshot()
    snapshot["baseline_inputs"]["orders"][0]["estimated_cost"] = 1
    monkeypatch.setattr(
        context_store,
        "transaction_cursor",
        lambda: (_ for _ in ()).throw(
            AssertionError("invalid snapshot must not reach the database")
        ),
    )

    with pytest.raises(ValueError, match="hash mismatch"):
        context_store.backfill_finance_baseline(
            92,
            baseline_inputs=snapshot["baseline_inputs"],
            baseline_metadata=snapshot["baseline_metadata"],
        )
