from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.schema.handoff_packs import FinanceBatchPack, FinanceFeaturePack
from app.schema.plannerAgent import (
    CrisisChange,
    CrisisDraft,
    CrisisPlannerOutput,
    ManualDraftCheckRequest,
    ManualCrisisChangeInput,
    ManualPlannerOptions,
    PaymentScheduleItem,
    PlannerContractBaseline,
    PlannerContractCandidate,
    PlannerInvoiceBaseline,
    PlannerOrderBaseline,
)
from app.service.planner import manual
from app.service.planner.crisis_adapter import build_planner_crisis_request


def _options() -> ManualPlannerOptions:
    baseline = PlannerContractBaseline(
        contract_id="CON-004",
        description="20-province cooperative network rollout",
        orders=[PlannerOrderBaseline(order_id="ORD-005")],
        invoices=[
            PlannerInvoiceBaseline(
                invoice_id="INV-OPEN",
                order_id="ORD-005",
                status="Open",
            ),
            PlannerInvoiceBaseline(
                invoice_id="INV-PAID",
                order_id="ORD-005",
                status="Paid",
                paid_date="2026-07-01",
            ),
        ],
    )
    return ManualPlannerOptions(
        contract=PlannerContractCandidate(
            contract_id="CON-004",
            description=baseline.description,
        ),
        baseline_session_id=7,
        baseline_hash="sha256:manual",
        contract_baseline=baseline,
        cashflow_months=["2026-08"],
        bank_products=[{"bank_product_id": "BANKPROD-003"}],
        credit_profiles=[{"credit_case_id": "CR-002"}],
        province_count_suggestion=20,
    )


def _scope_payload() -> ManualDraftCheckRequest:
    return ManualDraftCheckRequest.model_validate({
        "contract_id": "CON-004",
        "changes": [{
            "category": "scope",
            "target_path": "scope.number_of_provinces",
            "operation": "SET",
            "value": 24,
            "unit": "QUANTITY",
            "scope": "CONTRACT",
            "before_value": 20,
            "baseline_confirmed": True,
            "source_text": "Rollout expands from 20 to 24 provinces",
        }],
    })


@pytest.mark.parametrize(
    ("category", "target_path", "operation", "unit", "scope", "targets", "before"),
    [
        ("deadline", "contract.end_date", "SET", "DATE", "CONTRACT", [], None),
        ("deadline", "orders.due_date", "DELAY_BY", "DAYS", "SPECIFIC_ORDERS", ["ORD-005"], None),
        ("cost", "orders.estimated_cost", "INCREASE_BY", "PERCENT", "REMAINING_ORDERS", [], None),
        ("cost", "cashflow.direct_cost", "INCREASE_BY", "VND", "SPECIFIC_CASHFLOW_MONTHS", ["2026-08"], None),
        ("payment", "contract.payment_terms", "REPLACE_SCHEDULE", "TEXT", "CONTRACT", [], None),
        ("payment", "invoice.due_date", "ADVANCE_BY", "DAYS", "SPECIFIC_INVOICES", ["INV-OPEN"], None),
        ("finance_condition", "bank_product.annual_rate_or_fee", "INCREASE_BY", "PERCENT", "BANK_PRODUCT", ["BANKPROD-003"], None),
        ("finance_condition", "bank_product.processing_fee_rate", "SET", "PERCENT", "BANK_PRODUCT", ["BANKPROD-003"], None),
        ("finance_condition", "bank_product.collateral_ratio", "INCREASE_BY", "PERCENTAGE_POINTS", "BANK_PRODUCT", ["BANKPROD-003"], None),
        ("finance_condition", "credit_profile.collateral_or_basis", "SET", "TEXT", "CREDIT_PROFILE", ["CR-002"], None),
        ("scope", "scope.number_of_provinces", "SET", "QUANTITY", "CONTRACT", [], 20),
        ("scope", "scope.number_of_orders", "SET", "QUANTITY", "CONTRACT", [], 1),
    ],
)
def test_every_manual_target_path_has_an_exact_valid_mapping(
    category, target_path, operation, unit, scope, targets, before,
) -> None:
    item = ManualCrisisChangeInput.model_validate({
        "category": category,
        "target_path": target_path,
        "operation": operation,
        "value": "2026-09-30" if unit == "DATE" else ("new terms" if unit == "TEXT" else 5),
        "unit": unit,
        "scope": scope,
        "target_record_ids": targets,
        "before_value": before,
        "source_text": "Organizer announced a verified change",
    })
    assert manual._to_change(item, 1).target_path == target_path


def test_order_due_date_rejects_remaining_order_scope() -> None:
    item = ManualCrisisChangeInput.model_validate({
        "category": "deadline",
        "target_path": "orders.due_date",
        "operation": "DELAY_BY",
        "value": 5,
        "unit": "DAYS",
        "scope": "REMAINING_ORDERS",
        "source_text": "Organizer announced a delay",
    })
    with pytest.raises(ValueError, match="scope"):
        manual._to_change(item, 1)


def test_payment_schedule_requires_one_hundred_percent() -> None:
    with pytest.raises(ValidationError, match="total 100"):
        CrisisChange(
            change_id="change-1",
            category="payment",
            target_path="contract.payment_terms",
            operation="REPLACE_SCHEDULE",
            value="new schedule",
            unit="SCHEDULE",
            scope="CONTRACT",
            payment_schedule=[
                PaymentScheduleItem(
                    label="Deposit",
                    percentage=40,
                    due_date="2026-08-01",
                )
            ],
            source_text="New payment schedule",
            confidence=1,
        )


def test_manual_target_validation_rejects_paid_invoice() -> None:
    payload = ManualDraftCheckRequest.model_validate({
        "contract_id": "CON-004",
        "changes": [{
            "category": "payment",
            "target_path": "invoice.due_date",
            "operation": "DELAY_BY",
            "value": 30,
            "unit": "DAYS",
            "scope": "SPECIFIC_INVOICES",
            "target_record_ids": ["INV-PAID"],
            "source_text": "Payment delayed 30 days",
        }],
    })
    with pytest.raises(ValueError, match="outside the selected baseline"):
        manual._validate_targets(payload, _options())


def test_manual_check_persists_ready_draft_without_planner(monkeypatch) -> None:
    options = _options()
    monkeypatch.setattr(manual, "build_manual_options", lambda *args, **kwargs: options)

    async def validate(draft, *, baseline_session_id):
        assert baseline_session_id == 7
        assert draft.output.input_source == "MANUAL_FORM"
        return options.baseline_hash

    monkeypatch.setattr(
        "app.service.planner_execution_service.validate_planner_draft_execution",
        validate,
    )
    monkeypatch.setattr(
        manual.planner_store,
        "create_draft_with_session_items",
        lambda draft, items: draft,
    )
    result = asyncio.run(manual.check_manual_draft(
        _scope_payload(),
        candidates=[options.contract],
        baseline_loader=lambda _contract_id: options.contract_baseline,
        baseline_session_resolver=lambda _contract_id: 7,
    ))
    assert result.draft.status == "READY_FOR_CONFIRMATION"
    assert result.draft.input_source == "MANUAL_FORM"
    assert result.draft.changes[0].target_path == "scope.number_of_provinces"


def test_manual_con_004_cost_increase_and_delay_creates_ready_draft(
    monkeypatch,
) -> None:
    """CON-004: increase remaining-order costs 10% and delay the contract 10 days."""

    options = _options()
    payload = ManualDraftCheckRequest.model_validate({
        "contract_id": "CON-004",
        "changes": [
            {
                "category": "cost",
                "target_path": "orders.estimated_cost",
                "operation": "INCREASE_BY",
                "value": 10,
                "unit": "PERCENT",
                "scope": "REMAINING_ORDERS",
                "source_text": "Chi phí các order còn lại của CON-004 tăng 10%",
            },
            {
                "category": "deadline",
                "target_path": "contract.end_date",
                "operation": "DELAY_BY",
                "value": 10,
                "unit": "DAYS",
                "scope": "CONTRACT",
                "source_text": "Ngày kết thúc CON-004 bị lùi 10 ngày",
            },
        ],
    })
    monkeypatch.setattr(manual, "build_manual_options", lambda *args, **kwargs: options)

    async def validate(draft, *, baseline_session_id):
        assert baseline_session_id == options.baseline_session_id
        assert draft.output.contract_id == "CON-004"
        return options.baseline_hash

    monkeypatch.setattr(
        "app.service.planner_execution_service.validate_planner_draft_execution",
        validate,
    )
    monkeypatch.setattr(
        manual.planner_store,
        "create_draft_with_session_items",
        lambda draft, items: draft,
    )

    result = asyncio.run(manual.check_manual_draft(
        payload,
        candidates=[options.contract],
        baseline_loader=lambda _contract_id: options.contract_baseline,
        baseline_session_resolver=lambda _contract_id: options.baseline_session_id,
    ))

    assert result.draft.status == "READY_FOR_CONFIRMATION"
    assert result.draft.input_source == "MANUAL_FORM"
    assert [
        (
            change.category,
            change.target_path,
            change.operation,
            change.value,
            change.unit,
            change.scope,
        )
        for change in result.draft.changes
    ] == [
        (
            "cost",
            "orders.estimated_cost",
            "INCREASE_BY",
            10,
            "PERCENT",
            "REMAINING_ORDERS",
        ),
        (
            "deadline",
            "contract.end_date",
            "DELAY_BY",
            10,
            "DAYS",
            "CONTRACT",
        ),
    ]


def test_scope_change_enters_scenario_as_context_not_finance_row() -> None:
    now = datetime.now(UTC)
    output = CrisisPlannerOutput(
        draft_id="crisis-" + "a" * 32,
        contract_id="CON-004",
        status="CONFIRMED",
        assistant_message="confirmed",
        changes=[CrisisChange(
            change_id="change-1",
            category="scope",
            target_path="scope.number_of_provinces",
            operation="SET",
            value=24,
            unit="QUANTITY",
            scope="CONTRACT",
            before_value=20,
            source_text="Rollout expands from 20 to 24 provinces",
            confidence=1,
        )],
        input_source="MANUAL_FORM",
    )
    draft = CrisisDraft(
        output=output,
        baseline=PlannerContractBaseline(contract_id="CON-004"),
        created_at=now,
        updated_at=now,
    )
    finance = FinanceBatchPack(
        contract_ids=["CON-004"],
        packs=[FinanceFeaturePack(
            case_id="case",
            contract_id="CON-004",
            company_id="OPC-001",
            generated_at=now,
            handoff_summary="baseline",
        )],
    )
    request = build_planner_crisis_request(
        draft,
        baseline_session_id=7,
        baseline_hash="sha256:manual",
        graph_id="graph-7",
        scenario_id="scenario-manual",
        finance_pack=finance,
    )
    assert request.changes == []
    assert request.condition_changes == []
    assert request.scope_changes[0].before_value == 20
    assert request.scope_changes[0].after_value == 24
    assert request.input_source == "MANUAL_FORM"
