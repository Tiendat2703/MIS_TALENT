import pytest

from app.Agent import validated_pipeline
from app.Agent.config import pipeline_skip_validator
from app.Agent.validatorAgent import PROMPT_PATH
from app.Agent.bus import AgentEventBus
from app.Agent.hooks import AppContext
from app.schema.validatorAgent import (
    ChallengeTicket,
    ChecklistItemResult,
    ValidationReport,
)
from app.tools.ValidatorAgent.evidence import (
    STAGE_POLICY,
    _derive_run_log,
    _stage_events,
)


def test_risk_validator_treats_rr_005_as_active_rule() -> None:
    risk_policy = STAGE_POLICY["risk"]

    rr_005_policy = risk_policy["rule_status_policy"]["RR-005"]
    assert "ACTIVE rule" in rr_005_policy
    assert "NOT_APPLICABLE" in rr_005_policy
    assert "RULE_INACTIVE is valid only" in rr_005_policy


def test_risk_validator_prompt_does_not_force_rr_005_inactive() -> None:
    evaluation_note = STAGE_POLICY["risk"]["evaluation_note"]

    assert "RR-005 là rule hoạt động" in evaluation_note
    assert "không được ép thành RULE_INACTIVE" in evaluation_note


def test_finance_policy_separates_contract_scope_from_portfolio_scope() -> None:
    """Session 148 blocked CON-005 for numbers that were right.

    Its only invoice, INV-006, was still Not issued, so every collected and open
    figure was 0 — and the validator called that a contradiction of the portfolio's
    635m overdue and 45m confirmed cash, which belong to other contracts.
    """
    scope_note = STAGE_POLICY["finance"]["scope_note"]

    assert "packs[] là phạm vi contract" in scope_note
    assert "tuyệt đối không đối chiếu với tổng danh mục" in scope_note
    assert "Not issued" in scope_note
    assert "không được ra challenge ticket" in scope_note


def test_finance_checklist_states_the_two_scopes_rule() -> None:
    checklist = PROMPT_PATH.read_text(encoding="utf-8")

    two_scopes = checklist.split("Hai phạm vi số liệu, áp cho MỌI vòng đời hợp đồng:")
    assert len(two_scopes) == 2, "Finance checklist lost its two-scopes rule"
    rule = two_scopes[1].split("## ")[0]
    # The rule must sit outside the ACTIVE-only gates, which follow it.
    assert rule.index("Không được") < rule.index("contract_lifecycle=ACTIVE")
    assert "overdue_total" in rule and "confirmed_cash_total" in rule
    assert "chưa phát hành" in rule
    # Item 3 is a presence check, not a magnitude check.
    assert "không phải kiểm tra độ" in checklist


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_pipeline_skip_validator_accepts_true_values(monkeypatch, value) -> None:
    monkeypatch.setenv("PIPELINE_SKIP_VALIDATOR", value)

    assert pipeline_skip_validator() is True


@pytest.mark.parametrize("value", ["0", "false", "NO", "off", ""])
def test_pipeline_skip_validator_accepts_false_values(monkeypatch, value) -> None:
    monkeypatch.setenv("PIPELINE_SKIP_VALIDATOR", value)

    assert pipeline_skip_validator() is False


def test_pipeline_skip_validator_rejects_invalid_value(monkeypatch) -> None:
    monkeypatch.setenv("PIPELINE_SKIP_VALIDATOR", "sometimes")

    with pytest.raises(RuntimeError, match="PIPELINE_SKIP_VALIDATOR"):
        pipeline_skip_validator()


def _validation_report(verdict: str, attempt: int) -> ValidationReport:
    passed = verdict == "PASS"
    tickets = []
    if not passed:
        tickets.append(
            ChallengeTicket(
                ticket_id=f"FIN-{attempt}-01",
                stage="finance",
                target_agent="Finance_Agent",
                category="PROCESS",
                checklist_item="FIN-02",
                severity="HIGH",
                verdict=verdict,
                finding="Thiếu bước đối chiếu hóa đơn và giao dịch ngân hàng.",
                evidence="run_log.tools_called không có reconcile_bank.",
                required_action="Chạy lại reconcile_bank trước khi tạo Finance Pack.",
            )
        )
    return ValidationReport(
        session_id=77,
        stage="finance",
        attempt=attempt,
        validated_agent="Finance_Agent",
        verdict=verdict,
        checklist_results=[
            ChecklistItemResult(
                item_id="FIN-02",
                description="Có đối chiếu invoice và bank transaction",
                category="PROCESS",
                passed=passed,
                evidence=(
                    "reconcile_bank đã được gọi"
                    if passed
                    else "reconcile_bank chưa được gọi"
                ),
            )
        ],
        challenge_tickets=tickets,
        summary="PASS" if passed else "Finance cần chạy lại reconciliation.",
    )


@pytest.mark.asyncio
async def test_stage_rework_sends_tickets_back_then_revalidates(
    monkeypatch,
    tmp_path,
) -> None:
    bus = AgentEventBus(log_dir=tmp_path)
    monkeypatch.setattr(validated_pipeline, "event_bus", bus)
    reports: list[ValidationReport] = []
    gate_verdicts = ["REWORK_REQUIRED", "PASS"]
    stage_calls: list[tuple[int, list[str]]] = []

    async def fake_gate(session_id, stage, context, report_list, attempt):
        report = _validation_report(gate_verdicts.pop(0), attempt)
        report_list.append(report)
        return report

    async def run_stage(attempt, feedback):
        stage_calls.append((attempt, [ticket.ticket_id for ticket in feedback]))
        return {"attempt": attempt}

    monkeypatch.setattr(validated_pipeline, "_gate", fake_gate)
    context = AppContext(
        document_id="BATCH-77",
        original_input="{}",
        run_id=77,
        contract_ids=["CON-004"],
    )

    output, report = await validated_pipeline._run_stage_with_rework(
        77,
        "finance",
        context,
        reports,
        run_stage,
        max_attempts=3,
    )

    assert output == {"attempt": 2}
    assert report.verdict == "PASS"
    assert [item.verdict for item in reports] == ["REWORK_REQUIRED", "PASS"]
    assert stage_calls == [(1, []), (2, ["FIN-1-01"])]
    events = bus.get_snapshot(77)["events"]
    assert [event["type"] for event in events].count("stage_rework_requested") == 1
    second_attempt = [
        event
        for event in events
        if event["type"] == "stage_attempt_started"
        and event["data"]["attempt"] == 2
    ][0]
    assert second_attempt["target_agent"] == "Finance_Agent"
    assert second_attempt["data"]["validation_feedback"][0]["ticket_id"] == "FIN-1-01"
    assert events[-1]["type"] == "stage_rework_completed"


def test_both_pipelines_default_to_a_single_gated_attempt() -> None:
    """The gate is one-way by default: a non-PASS verdict blocks, it never reruns.

    The rework loop stays in the code for whoever wants it, but a run started from
    the API must behave like the three-gate pipeline it is documented to be, so the
    wiring — not just the constant — is what this pins.
    """
    import inspect

    assert validated_pipeline.DEFAULT_STAGE_MAX_ATTEMPTS == 1
    for pipeline in (
        validated_pipeline.run_validated_pipeline,
        validated_pipeline.run_validated_downstream_pipeline,
    ):
        parameter = inspect.signature(pipeline).parameters["stage_max_attempts"]
        assert parameter.default == 1


@pytest.mark.asyncio
async def test_default_budget_blocks_at_the_first_failed_verdict(
    monkeypatch,
    tmp_path,
) -> None:
    bus = AgentEventBus(log_dir=tmp_path)
    monkeypatch.setattr(validated_pipeline, "event_bus", bus)
    reports: list[ValidationReport] = []
    stage_calls: list[int] = []

    async def fake_gate(session_id, stage, context, report_list, attempt):
        report = _validation_report("REWORK_REQUIRED", attempt)
        report_list.append(report)
        return report

    async def run_stage(attempt, feedback):
        stage_calls.append(attempt)
        return {"attempt": attempt}

    monkeypatch.setattr(validated_pipeline, "_gate", fake_gate)
    context = AppContext(
        document_id="BATCH-79",
        original_input="{}",
        run_id=79,
        contract_ids=["CON-004"],
    )

    _, report = await validated_pipeline._run_stage_with_rework(
        79,
        "finance",
        context,
        reports,
        run_stage,
        max_attempts=validated_pipeline.DEFAULT_STAGE_MAX_ATTEMPTS,
    )

    assert not report.passed
    assert stage_calls == [1]
    event_types = [event["type"] for event in bus.get_snapshot(79)["events"]]
    assert "stage_rework_requested" not in event_types
    assert "stage_rework_completed" not in event_types
    # The tickets still reach the caller, which turns them into one run_review.
    assert [ticket.ticket_id for ticket in report.challenge_tickets] == ["FIN-1-01"]


def _patch_validator_run(monkeypatch, outcomes: list) -> list[str]:
    """Drive validate_stage's Runner with a scripted list of outcomes."""
    import agents

    from app.Agent import validatorAgent

    inputs: list[str] = []

    class _Result:
        def __init__(self, final_output):
            self.final_output = final_output

    async def fake_run(_agent, *, input, context, max_turns):
        inputs.append(input)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _Result(outcome)

    monkeypatch.setattr(agents.Runner, "run", staticmethod(fake_run))
    monkeypatch.setattr(validatorAgent, "get_validator_agent", lambda: object())
    return inputs


@pytest.mark.asyncio
async def test_a_rejected_report_is_repaired_on_the_second_try(
    monkeypatch,
    tmp_path,
) -> None:
    """Session 149 died because the validator answered PASS with ten tickets.

    The stage itself was fine — the Finance pack was already persisted — so a
    malformed QC report must cost one more validator call, not the whole run.
    """
    from agents.exceptions import ModelBehaviorError

    from app.Agent import validatorAgent

    bus = AgentEventBus(log_dir=tmp_path)
    monkeypatch.setattr(validatorAgent, "event_bus", bus)
    inputs = _patch_validator_run(
        monkeypatch,
        [
            ModelBehaviorError("PASS verdict must not carry challenge tickets"),
            _validation_report("PASS", 1),
        ],
    )

    report = await validatorAgent.validate_stage(
        77,
        "finance",
        context=AppContext(
            document_id="BATCH-77",
            original_input="{}",
            run_id=77,
            contract_ids=["CON-005"],
        ),
    )

    assert report.verdict == "PASS"
    assert report.challenge_tickets == []
    assert len(inputs) == 2
    assert "repair_instruction" not in inputs[0]
    assert "challenge_tickets phải là mảng rỗng" in inputs[1]
    types = [event["type"] for event in bus.get_snapshot(77)["events"]]
    assert types.count("validation_report_invalid") == 1
    assert types[-1] == "validation_finished"


@pytest.mark.asyncio
async def test_two_rejected_reports_leave_the_stage_unverified(
    monkeypatch,
    tmp_path,
) -> None:
    """No verdict means no gate — never a crash, and never an assumed PASS."""
    from agents.exceptions import ModelBehaviorError

    from app.Agent import validatorAgent

    bus = AgentEventBus(log_dir=tmp_path)
    monkeypatch.setattr(validatorAgent, "event_bus", bus)
    _patch_validator_run(
        monkeypatch,
        [
            ModelBehaviorError("PASS verdict must not carry challenge tickets"),
            ModelBehaviorError("PASS verdict must not carry challenge tickets"),
        ],
    )

    report = await validatorAgent.validate_stage(
        78,
        "risk",
        context=AppContext(
            document_id="BATCH-78",
            original_input="{}",
            run_id=78,
            contract_ids=["CON-005"],
        ),
    )

    assert report is None
    events = bus.get_snapshot(78)["events"]
    assert [event["type"] for event in events].count("validation_report_invalid") == 2
    skipped = events[-1]
    assert skipped["type"] == "validation_skipped"
    assert skipped["data"]["reason"] == "invalid_report"
    assert skipped["data"]["qc_verdict_missing"] is True
    assert "PASS verdict must not carry" in skipped["data"]["error"]


@pytest.mark.asyncio
async def test_a_crashed_validator_skips_its_gate_and_lets_the_run_continue(
    monkeypatch,
    tmp_path,
) -> None:
    """Session 149 lost a finished Finance pack to a validator fault.

    Whatever breaks inside the validator — the model, the network, the evidence
    tool — the remaining agents must still get to run. The gate goes unverified and
    says so in the log; it does not end the run.
    """
    from app.Agent import validatorAgent

    bus = AgentEventBus(log_dir=tmp_path)
    monkeypatch.setattr(validated_pipeline, "event_bus", bus)
    monkeypatch.setattr(validatorAgent, "event_bus", bus)
    reports: list[ValidationReport] = []
    stage_calls: list[int] = []

    async def exploding_validate_stage(*_args, **_kwargs):
        raise RuntimeError("Connection reset by peer")

    async def run_stage(attempt, feedback):
        stage_calls.append(attempt)
        return {"attempt": attempt}

    monkeypatch.setattr(
        validated_pipeline, "validate_stage", exploding_validate_stage
    )
    context = AppContext(
        document_id="BATCH-80",
        original_input="{}",
        run_id=80,
        contract_ids=["CON-005"],
    )

    output, report = await validated_pipeline._run_stage_with_rework(
        80,
        "finance",
        context,
        reports,
        run_stage,
        max_attempts=3,
    )

    # None is what every call site already reads as "no gate here, keep going".
    assert report is None
    assert output == {"attempt": 1}
    assert stage_calls == [1], "a validator fault must not rerun the stage"
    assert reports == [], "a stage with no verdict must not fake a report"
    skipped = [
        event
        for event in bus.get_snapshot(80)["events"]
        if event["type"] == "validation_skipped"
    ]
    assert len(skipped) == 1
    assert skipped[0]["data"]["reason"] == "validator_crashed"
    assert "Connection reset by peer" in skipped[0]["data"]["error"]


def test_the_prompt_reserves_challenge_tickets_for_failed_items() -> None:
    prompt = PROMPT_PATH.read_text(encoding="utf-8")

    assert "`challenge_tickets` là mảng RỖNG `[]`" in prompt
    assert "chỉ dành cho mục KHÔNG đạt" in prompt
    assert "không phải chỗ ghi biên bản" in prompt


@pytest.mark.asyncio
async def test_stage_skip_runs_once_without_calling_validator(
    monkeypatch,
    tmp_path,
) -> None:
    bus = AgentEventBus(log_dir=tmp_path)
    monkeypatch.setattr(validated_pipeline, "event_bus", bus)
    calls: list[tuple[int, list[ChallengeTicket]]] = []

    async def run_stage(attempt, feedback):
        calls.append((attempt, list(feedback)))
        return {"stage": "finance"}

    async def fail_gate(*_args, **_kwargs):
        raise AssertionError("Validator must not run when it is skipped")

    monkeypatch.setattr(validated_pipeline, "_gate", fail_gate)
    context = AppContext(
        document_id="BATCH-78",
        original_input="{}",
        run_id=78,
        contract_ids=["CON-005"],
    )
    reports: list[ValidationReport] = []

    output, report = await validated_pipeline._run_stage_with_optional_validator(
        78,
        "finance",
        context,
        reports,
        run_stage,
        max_attempts=3,
        skip_validator=True,
    )

    assert output == {"stage": "finance"}
    assert report is None
    assert calls == [(1, [])]
    assert reports == []
    events = bus.get_snapshot(78)["events"]
    assert [event["type"] for event in events] == [
        "stage_attempt_started",
        "stage_attempt_finished",
        "validation_skipped",
    ]
    assert events[-1]["data"]["reason"] == "PIPELINE_SKIP_VALIDATOR=true"


def test_validator_evidence_uses_latest_stage_attempt_only() -> None:
    snapshot = {
        "events": [
            {
                "run_id": "77",
                "ts": "2026-07-29T01:00:00+00:00",
                "type": "stage_attempt_started",
                "agent": "Pipeline",
                "target_agent": "Finance_Agent",
                "data": {"stage": "finance", "attempt": 1},
            },
            {
                "run_id": "77",
                "ts": "2026-07-29T01:00:01+00:00",
                "type": "tool_started",
                "agent": "Finance_Agent",
                "tool_name": "load_and_validate",
                "data_sources": [],
            },
            {
                "run_id": "77",
                "ts": "2026-07-29T01:00:02+00:00",
                "type": "validation_challenge",
                "agent": "Validator_Agent",
                "target_agent": "Finance_Agent",
            },
            {
                "run_id": "77",
                "ts": "2026-07-29T01:00:03+00:00",
                "type": "stage_attempt_started",
                "agent": "Pipeline",
                "target_agent": "Finance_Agent",
                "data": {
                    "stage": "finance",
                    "attempt": 2,
                    "validation_feedback": [{"ticket_id": "FIN-1-01"}],
                },
            },
            {
                "run_id": "77",
                "ts": "2026-07-29T01:00:04+00:00",
                "type": "tool_started",
                "agent": "Finance_Agent",
                "tool_name": "reconcile_bank",
                "task": "Reconcile invoices and bank transactions",
                "data_sources": [
                    {"label": "07_INVOICES"},
                    {"label": "08_BANK_TXN"},
                ],
            },
            {
                "run_id": "77",
                "ts": "2026-07-29T01:00:05+00:00",
                "type": "stage_attempt_finished",
                "agent": "Finance_Agent",
                "data": {"stage": "finance", "attempt": 2},
            },
        ]
    }

    latest_events = _stage_events(snapshot, "Finance_Agent", "finance")
    run_log = _derive_run_log(latest_events, "Finance_Agent")

    assert run_log["attempt"] == 2
    assert run_log["tools_called"] == ["reconcile_bank"]
    assert run_log["input_sources_used"] == ["07_INVOICES", "08_BANK_TXN"]
    assert run_log["validation_feedback_received"] == [{"ticket_id": "FIN-1-01"}]
    assert run_log["status"] == "completed"
