from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.schema.calculation_graph import CalculationNodeType
from app.service import calculation_graph_service
from tests.test_calculation_graph_parser import _baseline_logs


class _Pack:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def model_dump(self, *, mode: str) -> dict:
        assert mode == "json"
        return deepcopy(self.payload)


def _context() -> SimpleNamespace:
    return SimpleNamespace(
        session_id=82,
        finance_pack=_Pack(
            {
                "contract_ids": ["CON-005"],
                "packs": [{"contract_id": "CON-005"}],
                "portfolio_analysis": {},
                "baseline_inputs": {
                    "orders": [
                        {
                            "order_id": "ORD-007",
                            "contract_id": "CON-005",
                            "estimated_cost": 568_000_000,
                        }
                    ],
                    "cashflow": [],
                    "profile": {},
                },
                "baseline_metadata": {
                    "schema_version": "finance-crisis-baseline-v1",
                    "source_snapshot_hash": "sha256:test",
                },
            }
        ),
        risk_pack=_Pack(
            {
                "contract_ids": ["CON-005"],
                "packs": [{"contract_id": "CON-005"}],
            }
        ),
        decision_pack=_Pack(
            {
                "decisions": [{"contract_id": "CON-005"}],
            }
        ),
    )


def test_parse_calculation_graph_loads_context_and_adapts_packs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context()
    captured: dict = {}
    sentinel = object()

    def fake_load(session_id: int):
        assert session_id == 82
        return context

    def fake_parse(
        _self,
        baseline_session_id: int,
        finance_log: dict,
        risk_log: dict,
        decision_log: dict,
        **_kwargs,
    ):
        captured.update(
            baseline_session_id=baseline_session_id,
            finance_log=finance_log,
            risk_log=risk_log,
            decision_log=decision_log,
        )
        return sentinel

    monkeypatch.setattr(
        calculation_graph_service,
        "load_pipeline_context",
        fake_load,
    )
    monkeypatch.setattr(
        calculation_graph_service.CalculationGraphParser,
        "parse",
        fake_parse,
    )

    result = calculation_graph_service.parse_calculation_graph(82)

    assert result is sentinel
    assert captured["baseline_session_id"] == 82
    assert captured["finance_log"]["stage"] == "finance"
    assert captured["finance_log"]["response"]["contract_ids"] == ["CON-005"]
    assert captured["finance_log"]["baseline_inputs"]["orders"][0][
        "estimated_cost"
    ] == 568_000_000
    assert captured["finance_log"]["baseline_metadata"][
        "source_snapshot_hash"
    ] == "sha256:test"
    assert captured["risk_log"]["response"]["contract_ids"] == ["CON-005"]
    assert captured["decision_log"]["response"]["decisions"][0][
        "contract_id"
    ] == "CON-005"


def test_context_adapter_accepts_raw_pack_dicts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_context = _context()
    raw_context = {
        "session_id": model_context.session_id,
        "finance_pack": model_context.finance_pack.model_dump(mode="json"),
        "risk_pack": model_context.risk_pack.model_dump(mode="json"),
        "decision_pack": model_context.decision_pack.model_dump(mode="json"),
    }
    captured: dict = {}

    def fake_parse(
        _self,
        baseline_session_id: int,
        finance_log: dict,
        risk_log: dict,
        decision_log: dict,
        **_kwargs,
    ):
        captured["finance_log"] = finance_log
        return baseline_session_id, risk_log, decision_log

    monkeypatch.setattr(
        calculation_graph_service.CalculationGraphParser,
        "parse",
        fake_parse,
    )

    result = calculation_graph_service.parse_calculation_graph_from_context(
        raw_context
    )

    assert result[0] == 82
    assert captured["finance_log"]["baseline_inputs"]["orders"][0][
        "order_id"
    ] == "ORD-007"


def test_context_adapter_builds_a_stable_contract_owned_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context()
    captured: dict = {}

    def fake_parse(
        _self,
        baseline_session_id: int,
        finance_log: dict,
        risk_log: dict,
        decision_log: dict,
        *,
        graph_id: str | None = None,
    ):
        captured.update(
            baseline_session_id=baseline_session_id,
            finance=finance_log["response"],
            risk=risk_log["response"],
            decision=decision_log["response"],
            graph_id=graph_id,
        )
        return graph_id

    monkeypatch.setattr(
        calculation_graph_service.CalculationGraphParser,
        "parse",
        fake_parse,
    )

    result = calculation_graph_service.parse_calculation_graph_from_context(
        context,
        contract_id="CON-005",
    )

    assert result == "CALC-CONTRACT-CON-005"
    assert captured["baseline_session_id"] == 82
    assert captured["finance"]["contract_ids"] == ["CON-005"]
    assert [item["contract_id"] for item in captured["finance"]["packs"]] == [
        "CON-005"
    ]
    assert [item["contract_id"] for item in captured["risk"]["packs"]] == [
        "CON-005"
    ]
    assert [
        item["contract_id"] for item in captured["decision"]["decisions"]
    ] == ["CON-005"]


def test_contract_graph_rejects_a_contract_outside_the_completed_context() -> None:
    with pytest.raises(LookupError, match="Finance pack does not contain"):
        calculation_graph_service.parse_calculation_graph_from_context(
            _context(),
            contract_id="CON-999",
        )


def test_writer_publishes_one_stable_graph_per_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = SimpleNamespace(
        session_id=82,
        finance_pack=SimpleNamespace(contract_ids=["CON-004", "CON-005"]),
        risk_pack=object(),
        decision_pack=object(),
    )
    parsed_contracts: list[str] = []
    written_graphs: list[str] = []

    def fake_parse(_context, *, contract_id: str):
        parsed_contracts.append(contract_id)
        return SimpleNamespace(graph_id=f"CALC-CONTRACT-{contract_id}")

    class FakeRepository:
        def __init__(self, _settings):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def verify_connectivity(self):
            return None

        def ensure_schema(self):
            return None

        def write_graph(self, pack):
            written_graphs.append(pack.graph_id)
            return {
                "graph_id": pack.graph_id,
                "status": "ACTIVE",
                "nodes": 10,
                "edges": 12,
            }

    monkeypatch.setattr(
        calculation_graph_service,
        "load_pipeline_context",
        lambda _session_id: context,
    )
    monkeypatch.setattr(
        calculation_graph_service,
        "parse_calculation_graph_from_context",
        fake_parse,
    )
    monkeypatch.setattr(
        calculation_graph_service,
        "Neo4jCalculationGraphRepository",
        FakeRepository,
    )

    result = calculation_graph_service.write_contract_calculation_graphs(
        82,
        settings=SimpleNamespace(),
    )

    assert parsed_contracts == ["CON-004", "CON-005"]
    assert written_graphs == [
        "CALC-CONTRACT-CON-004",
        "CALC-CONTRACT-CON-005",
    ]
    assert [item["contract_id"] for item in result["graphs"]] == [
        "CON-004",
        "CON-005",
    ]


def test_context_adapter_requires_completed_pipeline_packs() -> None:
    context = _context()
    context.decision_pack = None

    with pytest.raises(
        LookupError,
        match=r"Baseline context 82 is missing packs: decision_pack",
    ):
        calculation_graph_service.parse_calculation_graph_from_context(context)


def test_context_baseline_inputs_materialize_crisis_seed_nodes() -> None:
    finance, risk, decision = _baseline_logs()
    finance_pack = deepcopy(finance["response"])
    finance_pack["baseline_inputs"] = {
        "orders": [],
        "cashflow": [
            {
                "month": "2026-06",
                "expected_cash_out": 610_000_000,
                "direct_cost": 420_000_000,
                "cash_reserve_minimum": 550_000_000,
                "projected_closing_cash": -160_000_000,
            }
        ],
        "profile": {},
    }
    finance_pack["baseline_metadata"] = {
        "source_snapshot_hash": "sha256:test",
    }

    pack = calculation_graph_service.parse_calculation_graph_from_context(
        {
            "session_id": 82,
            "finance_pack": finance_pack,
            "risk_pack": risk["response"],
            "decision_pack": decision["response"],
        }
    )

    direct_cost = next(
        node
        for node in pack.nodes
        if node.canonical_key == "cashflow:2026-06:direct_cost"
    )
    assert direct_cost.node_type is CalculationNodeType.INPUT
    assert direct_cost.value_json == 420_000_000


def test_parse_calculation_graph_rejects_wrong_loaded_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context()
    context.session_id = 83
    monkeypatch.setattr(
        calculation_graph_service,
        "load_pipeline_context",
        lambda _session_id: context,
    )

    with pytest.raises(RuntimeError, match="does not match requested session"):
        calculation_graph_service.parse_calculation_graph(82)
