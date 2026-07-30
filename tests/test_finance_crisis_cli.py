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


def _payment_context():
    context = _context()
    context.finance_pack.baseline_inputs["contracts"] = [{
        "contract_id": "CON-005",
        "contract_value": 1_000_000_000,
        "start_date": "2026-06-01",
        "end_date": "2026-12-31",
        "payment_terms": "Possible LC/trade finance",
    }]
    context.finance_pack.baseline_inputs["invoices"] = []
    context.finance_pack.baseline_inputs[
        "invoice_reference_date"
    ] = "2026-07-30"
    context.finance_pack.baseline_metadata[
        "schema_version"
    ] = "finance-baseline-v2"
    return context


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
    calculation_trace = [
        SimpleNamespace(
            sequence=1,
            stage="APPLY_CHANGE",
            status="COMPLETE",
            component=(
                "app.service.finance_crisis_service.apply_change_value"
            ),
            inputs={"before_value": 420_000_000},
            outputs={
                "after_value": 470_000_000,
                "delta": 50_000_000,
            },
        )
    ]
    finance_result = SimpleNamespace(
        target_key="cashflow:2026-06:direct_cost",
        before=SimpleNamespace(target_value=420_000_000),
        after=SimpleNamespace(target_value=470_000_000),
        deltas=SimpleNamespace(target_value=50_000_000),
        execution_mode="DETERMINISTIC_FINANCE_ENGINE",
        finance_sdk_agent_called=False,
        calculators_run=["liquidity_funding"],
        calculation_trace=calculation_trace,
        allocation=None,
    )
    return SimpleNamespace(
        scenario_id="CRISIS-BACKFILL",
        finance_result=finance_result,
        execution=SimpleNamespace(
            mode="DETERMINISTIC_FINANCE_ENGINE",
            finance_sdk_agent_called=False,
            graph_mode="CONTEXT_IN_MEMORY",
            steps=[
                SimpleNamespace(
                    sequence=1,
                    stage="RECALCULATE_FINANCE",
                    status="COMPLETE",
                    component=(
                        "app.service.finance_crisis_service."
                        "recalculate_finance_crisis"
                    ),
                    details={
                        "calculators_run": ["liquidity_funding"],
                    },
                )
            ],
        ),
        graph_impact={"impacted_nodes": [{
            "canonical_key": "cashflow:2026-06:funding_need",
        }]},
    )


def _batch_result():
    changes = [
        SimpleNamespace(
            application_sequence=1,
            change_id="CHG-CLI-001",
            target_key="order:ORD-007:estimated_cost",
            baseline_before=568_000_000,
            change_after=573_000_000,
            change_delta=5_000_000,
            scenario_after=573_000_000,
            allocation=None,
        ),
        SimpleNamespace(
            application_sequence=2,
            change_id="CHG-CLI-002",
            target_key="cashflow:2026-06:direct_cost",
            baseline_before=420_000_000,
            change_after=422_000_000,
            change_delta=2_000_000,
            scenario_after=427_000_000,
            allocation=None,
        ),
    ]
    finance_result = SimpleNamespace(
        execution_mode="DETERMINISTIC_FINANCE_ENGINE",
        finance_sdk_agent_called=False,
        changes=changes,
        calculators_run=["margin_analysis", "liquidity_funding"],
        calculation_trace=[],
        stacked_cost_effects_applied=True,
    )
    return SimpleNamespace(
        scenario_id="CRISIS-BATCH",
        finance_result=finance_result,
        execution=None,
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


def test_target_options_and_cli_support_contract_payment_terms(
    monkeypatch,
) -> None:
    context = _payment_context()
    options = cli._target_options(
        context.finance_pack,
        contract_id="CON-005",
    )
    payment = next(
        option
        for option in options
        if option["target_type"] == "CONTRACT_PAYMENT_TERMS"
    )
    assert payment == {
        "target_key": "contract:CON-005:payment_terms",
        "target_type": "CONTRACT_PAYMENT_TERMS",
        "contract_id": "CON-005",
        "record_id": "CON-005",
        "current_value": "Possible LC/trade finance",
        "unit": "TEXT",
    }

    captured: dict = {}
    monkeypatch.setattr(
        cli,
        "load_pipeline_context",
        lambda _id: context,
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
        "82",
        "--target-key",
        "contract:CON-005:payment_terms",
        "--operation",
        "REPLACE",
        "--value",
        "Working capital 40%",
        "--dry-run",
    ])

    assert exit_code == 0
    change = captured["request"].change
    assert change.target_key == "contract:CON-005:payment_terms"
    assert change.crisis_field.value == "payment_change"
    assert change.operation.value == "REPLACE"
    assert change.unit == "TEXT"
    assert change.value == "Working capital 40%"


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


def test_one_repeatable_change_uses_single_scenario_service(
    monkeypatch,
) -> None:
    captured: dict = {"single_calls": 0, "batch_calls": 0}
    monkeypatch.setattr(cli, "load_pipeline_context", lambda _id: _context())

    def fake_single(request, *, context_record, persist):
        captured["single_calls"] += 1
        captured.update(
            request=request,
            context_record=context_record,
            persist=persist,
        )
        return _direct_cost_result()

    def fake_batch(*_args, **_kwargs):
        captured["batch_calls"] += 1
        raise AssertionError("one --change must use the single service")

    monkeypatch.setattr(cli, "create_crisis_scenario", fake_single)
    monkeypatch.setattr(cli, "create_crisis_batch_scenario", fake_batch)

    exit_code = cli.main([
        "--session-id",
        "82",
        "--change",
        "cashflow:2026-06:direct_cost",
        "ADD",
        "50000000",
        "VND",
        "--dry-run",
    ])

    assert exit_code == 0
    assert captured["single_calls"] == 1
    assert captured["batch_calls"] == 0
    assert captured["persist"] is False
    assert captured["request"].change.change_id == "CHG-CLI-001"
    assert captured["request"].change.target_key == (
        "cashflow:2026-06:direct_cost"
    )
    assert captured["request"].change.value == 50_000_000


def test_two_repeatable_changes_use_one_batch_scenario(
    monkeypatch,
    capsys,
) -> None:
    captured: dict = {"single_calls": 0, "batch_calls": 0}
    monkeypatch.setattr(cli, "load_pipeline_context", lambda _id: _context())

    def fake_single(*_args, **_kwargs):
        captured["single_calls"] += 1
        raise AssertionError("two --change groups must use the batch service")

    def fake_batch(request, *, context_record, persist):
        captured["batch_calls"] += 1
        captured.update(
            request=request,
            context_record=context_record,
            persist=persist,
        )
        return _batch_result()

    monkeypatch.setattr(cli, "create_crisis_scenario", fake_single)
    monkeypatch.setattr(cli, "create_crisis_batch_scenario", fake_batch)

    exit_code = cli.main([
        "--session-id",
        "82",
        "--allow-stacked-cost-effects",
        "--change",
        "order:ORD-007:estimated_cost",
        "ADD",
        "5000000",
        "VND",
        "--change",
        "cashflow:2026-06:direct_cost",
        "ADD",
        "2000000",
        "VND",
    ])

    assert exit_code == 0
    assert captured["single_calls"] == 0
    assert captured["batch_calls"] == 1
    assert captured["persist"] is True
    assert captured["request"].allow_stacked_cost_effects is True
    assert [
        change.change_id
        for change in captured["request"].changes
    ] == ["CHG-CLI-001", "CHG-CLI-002"]
    assert [
        change.target_key
        for change in captured["request"].changes
    ] == [
        "order:ORD-007:estimated_cost",
        "cashflow:2026-06:direct_cost",
    ]
    terminal = capsys.readouterr()
    assert "batch_change_outcomes: 2" in terminal.out
    assert "changes: 2" in terminal.out
    assert "scenario_after=427000000" in terminal.out


def test_repeatable_change_rejects_mixed_legacy_flags(
    monkeypatch,
    capsys,
) -> None:
    monkeypatch.setattr(
        cli,
        "load_pipeline_context",
        lambda _id: (_ for _ in ()).throw(
            AssertionError("mixed flags must fail before loading context")
        ),
    )

    exit_code = cli.main([
        "--session-id",
        "82",
        "--change",
        "cashflow:2026-06:direct_cost",
        "ADD",
        "50000000",
        "VND",
        "--target-key",
        "cashflow:2026-06:direct_cost",
    ])

    assert exit_code == 2
    terminal = capsys.readouterr()
    assert "--change cannot be combined" in terminal.err
    assert "--target-key" in terminal.err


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
    terminal = capsys.readouterr()
    assert "CURRENT Finance database" in terminal.err
    assert "Crisis execution trace:" in terminal.out
    assert "finance_sdk_agent_called: False" in terminal.out
    assert "Finance calculation trace:" in terminal.out
    assert "APPLY_CHANGE" in terminal.out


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
