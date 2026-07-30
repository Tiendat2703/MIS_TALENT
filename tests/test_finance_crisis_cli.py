from __future__ import annotations

from types import SimpleNamespace

from tests import run_finance_crisis_scenario as cli


def _context():
    finance_pack = SimpleNamespace(
        contract_ids=["CON-005"],
        packs=[
            SimpleNamespace(
                contract_id="CON-005",
                contract_name="Demo contract",
            )
        ],
        baseline_inputs={
            "orders": [{
                "order_id": "ORD-007",
                "contract_id": "CON-005",
                "estimated_cost": 568_000_000,
            }],
            "cashflow": [{
                "month": "2026-06",
                "direct_cost": 420_000_000,
            }],
        },
        baseline_metadata={"schema_version": "finance-baseline-v1"},
    )
    return SimpleNamespace(session_id=82, finance_pack=finance_pack)


def _legacy_context():
    finance_pack = SimpleNamespace(
        contract_ids=["CON-005"],
        packs=[
            SimpleNamespace(
                contract_id="CON-005",
                contract_name="Demo contract",
            )
        ],
        baseline_inputs={},
        baseline_metadata={},
    )
    return SimpleNamespace(session_id=92, finance_pack=finance_pack)


def _direct_cost_result():
    finance_result = SimpleNamespace(
        target_key="cashflow:2026-06:direct_cost",
        before=SimpleNamespace(target_value=420_000_000),
        after=SimpleNamespace(target_value=470_000_000),
        deltas=SimpleNamespace(target_value=50_000_000),
        calculators_run=["liquidity_funding"],
        allocation=None,
    )
    return SimpleNamespace(
        scenario_id="CRISIS-BACKFILL",
        finance_result=finance_result,
        graph_impact={"impacted_nodes": [{
            "canonical_key": "cashflow:2026-06:funding_need",
        }]},
    )


def _snapshot():
    return {
        "baseline_inputs": {
            "orders": [],
            "cashflow": [{
                "month": "2026-06",
                "direct_cost": 420_000_000,
            }],
            "profile": {},
        },
        "baseline_metadata": {
            "schema_version": "finance-baseline-v1",
            "finance_formula_version": "finance-formulas-v1",
            "source_snapshot_hash": "sha256:test",
        },
    }


def test_target_options_include_order_and_portfolio_cashflow() -> None:
    options = cli._target_options(
        _context().finance_pack,
        contract_id="CON-005",
    )

    assert [option["target_key"] for option in options] == [
        "order:ORD-007:estimated_cost",
        "cashflow:2026-06:direct_cost",
    ]
    assert cli._resolve_target_key(
        options,
        target_key=None,
        target_index=1,
    ) == "order:ORD-007:estimated_cost"


def test_cli_dry_run_selects_target_without_persisting(
    monkeypatch,
    capsys,
) -> None:
    captured: dict = {}
    finance_result = SimpleNamespace(
        target_key="order:ORD-007:estimated_cost",
        before=SimpleNamespace(target_value=568_000_000),
        after=SimpleNamespace(target_value=653_200_000),
        deltas=SimpleNamespace(target_value=85_200_000),
        calculators_run=["margin_analysis", "liquidity_funding"],
        allocation=None,
    )
    result = SimpleNamespace(
        scenario_id="CRISIS-DRY",
        finance_result=finance_result,
        graph_impact={"impacted_nodes": [{
            "canonical_key": "allocated_order_margin_rate",
        }]},
    )
    monkeypatch.setattr(cli, "load_pipeline_context", lambda _id: _context())

    def fake_create(request, *, context_record, persist):
        captured.update(
            request=request,
            context_record=context_record,
            persist=persist,
        )
        return result

    monkeypatch.setattr(cli, "create_crisis_scenario", fake_create)

    exit_code = cli.main([
        "--session-id",
        "82",
        "--target-index",
        "1",
        "--operation",
        "INCREASE_PERCENT",
        "--value",
        "15",
        "--dry-run",
    ])

    assert exit_code == 0
    assert captured["persist"] is False
    assert captured["request"].change.target_key == (
        "order:ORD-007:estimated_cost"
    )
    assert captured["request"].change.value == 15
    assert captured["request"].change.unit == "PERCENT"
    assert "saved_to_context.FinanceChange: False" in capsys.readouterr().out


def test_legacy_context_requires_explicit_backfill_flag(
    monkeypatch,
    capsys,
) -> None:
    monkeypatch.setattr(
        cli,
        "load_pipeline_context",
        lambda _id: _legacy_context(),
    )
    monkeypatch.setattr(
        cli,
        "load_all",
        lambda: (_ for _ in ()).throw(AssertionError("must not load DB")),
    )

    exit_code = cli.main(["--session-id", "92", "--list-targets"])

    assert exit_code == 2
    assert "--backfill-from-current-db" in capsys.readouterr().err


def test_legacy_dry_run_backfills_only_in_memory(
    monkeypatch,
    capsys,
) -> None:
    captured: dict = {}
    monkeypatch.setattr(
        cli,
        "load_pipeline_context",
        lambda _id: _legacy_context(),
    )
    monkeypatch.setattr(cli, "load_all", lambda: {"source": "database"})
    monkeypatch.setattr(
        cli,
        "build_finance_baseline_snapshot",
        lambda _data: _snapshot(),
    )
    monkeypatch.setattr(
        cli,
        "backfill_finance_baseline",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("dry-run must not persist baseline")
        ),
    )

    def fake_create(request, *, context_record, persist):
        captured.update(
            request=request,
            context_record=context_record,
            persist=persist,
        )
        return _direct_cost_result()

    monkeypatch.setattr(cli, "create_crisis_scenario", fake_create)

    exit_code = cli.main([
        "--session-id",
        "92",
        "--backfill-from-current-db",
        "--target-key",
        "cashflow:2026-06:direct_cost",
        "--operation",
        "ADD",
        "--value",
        "50000000",
        "--unit",
        "VND",
        "--dry-run",
    ])

    assert exit_code == 0
    assert captured["persist"] is False
    metadata = captured["context_record"].finance_pack.baseline_metadata
    assert metadata["baseline_origin"] == "BACKFILL_CURRENT_DATABASE"
    assert metadata["backfilled_for_session_id"] == 92
    assert (
        metadata["historical_fidelity"]
        == "CURRENT_DATABASE_NOT_ORIGINAL_RUN"
    )
    assert "CURRENT Finance database" in capsys.readouterr().err


def test_legacy_persisted_run_backfills_context_before_scenario(
    monkeypatch,
) -> None:
    context = _legacy_context()
    captured: dict = {}
    monkeypatch.setattr(cli, "load_pipeline_context", lambda _id: context)
    monkeypatch.setattr(cli, "load_all", lambda: {"source": "database"})
    monkeypatch.setattr(
        cli,
        "build_finance_baseline_snapshot",
        lambda _data: _snapshot(),
    )

    def fake_backfill(session_id, *, baseline_inputs, baseline_metadata):
        captured["backfill"] = {
            "session_id": session_id,
            "baseline_inputs": baseline_inputs,
            "baseline_metadata": baseline_metadata,
        }
        pack = _legacy_context().finance_pack
        pack.baseline_inputs = baseline_inputs
        pack.baseline_metadata = baseline_metadata
        return pack

    def fake_create(request, *, context_record, persist):
        captured["create"] = {
            "request": request,
            "context_record": context_record,
            "persist": persist,
        }
        return _direct_cost_result()

    monkeypatch.setattr(cli, "backfill_finance_baseline", fake_backfill)
    monkeypatch.setattr(cli, "create_crisis_scenario", fake_create)

    exit_code = cli.main([
        "--session-id",
        "92",
        "--backfill-from-current-db",
        "--target-key",
        "cashflow:2026-06:direct_cost",
        "--operation",
        "ADD",
        "--value",
        "50000000",
    ])

    assert exit_code == 0
    assert captured["backfill"]["session_id"] == 92
    assert captured["create"]["persist"] is True
    assert (
        captured["create"]["context_record"].finance_pack.baseline_inputs
        == _snapshot()["baseline_inputs"]
    )
