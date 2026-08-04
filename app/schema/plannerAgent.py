"""Public and internal schemas for the isolated Crisis Planner."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from app.schema.handoff_packs import StrictModel


PlannerStatus = Literal[
    "COLLECTING",
    "NEEDS_CLARIFICATION",
    "READY_FOR_CONFIRMATION",
    "CONFIRMED",
]
PlannerIntent = Literal["GENERAL", "CONTRACT"]
ContractMatchBasis = Literal[
    "EXACT_ID",
    "CUSTOMER",
    "DESCRIPTION",
    "STATUS",
    "CURRENT_DRAFT",
    "AMBIGUOUS",
]
ChangeCategory = Literal["deadline", "cost", "payment", "finance_condition"]
ChangeOperation = Literal[
    "SET",
    "INCREASE_BY",
    "DECREASE_BY",
    "DELAY_BY",
    "ADVANCE_BY",
    "REPLACE_SCHEDULE",
]
ChangeUnit = Literal[
    "DAYS",
    "DATE",
    "VND",
    "PERCENT",
    "PERCENTAGE_POINTS",
    "SCHEDULE",
    "MONTHS",
    "TEXT",
]
ChangeScope = Literal[
    "CONTRACT",
    "REMAINING_ORDERS",
    "SPECIFIC_ORDERS",
    "SPECIFIC_CASHFLOW_MONTHS",
    "UNPAID_INVOICES",
    "SPECIFIC_INVOICES",
    "BANK_PRODUCT",
    "CREDIT_PROFILE",
]
# ``17_CRISIS_CARD_TEMPLATE`` scopes finance_condition_change to "bank product
# or credit profile"; the exact column stays explicit so Crisis never guesses
# which commercial term a live announcement moves.
BankProductField = Literal[
    "collateral_ratio",
    "annual_rate_or_fee",
    "processing_fee_rate",
    "minimum_amount",
]
CreditProfileField = Literal[
    "requested_amount",
    "tenor",
    "eligibility_score",
    "collateral_or_basis",
]
ConditionField = Literal[
    "collateral_ratio",
    "annual_rate_or_fee",
    "processing_fee_rate",
    "minimum_amount",
    "requested_amount",
    "tenor",
    "eligibility_score",
    "collateral_or_basis",
]
_BANK_PRODUCT_FIELDS: frozenset[str] = frozenset(
    ("collateral_ratio", "annual_rate_or_fee", "processing_fee_rate", "minimum_amount")
)
_CREDIT_PROFILE_FIELDS: frozenset[str] = frozenset(
    ("requested_amount", "tenor", "eligibility_score", "collateral_or_basis")
)


_RECORD_ID_SHAPE = re.compile(
    r"^(CON|ORD|INV|TXN|CUS|CR|ACC|SUP|BANKPROD)[\s\-_]*([0-9A-Za-z]+)$",
    re.I,
)


def _normalize_record_id(value: str) -> str:
    """Return a workbook record id in its canonical ``PREFIX-SUFFIX`` shape."""
    text = " ".join(str(value).split()).strip()
    match = _RECORD_ID_SHAPE.match(text)
    if match is None:
        return text
    return f"{match.group(1).upper()}-{match.group(2).upper()}"


class CrisisChange(StrictModel):
    change_id: str = Field(pattern=r"^change-[1-9][0-9]*$")
    category: ChangeCategory
    operation: ChangeOperation
    value: str | float
    unit: ChangeUnit
    scope: ChangeScope
    target_record_ids: list[str] = Field(default_factory=list)
    # Only finance_condition names an exact commercial column; the other three
    # categories derive their column from category + scope.
    target_field: ConditionField | None = None
    source_text: str = Field(min_length=1, max_length=1_000)
    confidence: float = Field(ge=0, le=1)

    @field_validator("target_record_ids")
    @classmethod
    def normalize_target_record_ids(cls, values: list[str]) -> list[str]:
        # A judge reads a Crisis Card aloud and the operator types what they
        # hear: "ORD 005", "ord-005", "ORD005". The workbook key is ORD-005, and
        # downstream lookup is exact, so an unnormalised id fails at execution
        # long after the chat looked correct. Only the shape is repaired here;
        # an id that does not exist still fails, loudly, against the baseline.
        normalized = [_normalize_record_id(value) for value in values]
        if any(not value for value in normalized):
            raise ValueError("target_record_ids must not contain blank values")
        if len(normalized) != len(set(normalized)):
            raise ValueError("target_record_ids must be unique")
        return normalized

    @model_validator(mode="after")
    def validate_category_mapping(self) -> "CrisisChange":
        allowed: dict[str, tuple[set[str], set[str], set[str]]] = {
            "deadline": (
                {"SET", "DELAY_BY", "ADVANCE_BY"},
                {"DAYS", "DATE"},
                {"CONTRACT", "REMAINING_ORDERS", "SPECIFIC_ORDERS"},
            ),
            "cost": (
                {"SET", "INCREASE_BY", "DECREASE_BY"},
                {"VND", "PERCENT"},
                {
                    "CONTRACT",
                    "REMAINING_ORDERS",
                    "SPECIFIC_ORDERS",
                    "SPECIFIC_CASHFLOW_MONTHS",
                },
            ),
            "payment": (
                {
                    "SET",
                    "INCREASE_BY",
                    "DECREASE_BY",
                    "DELAY_BY",
                    "ADVANCE_BY",
                    "REPLACE_SCHEDULE",
                },
                {"DAYS", "DATE", "VND", "PERCENT", "SCHEDULE", "TEXT"},
                {"CONTRACT", "UNPAID_INVOICES", "SPECIFIC_INVOICES"},
            ),
            "finance_condition": (
                {"SET", "INCREASE_BY", "DECREASE_BY"},
                {"VND", "PERCENT", "PERCENTAGE_POINTS", "MONTHS", "TEXT"},
                {"BANK_PRODUCT", "CREDIT_PROFILE"},
            ),
        }
        operations, units, scopes = allowed[self.category]
        if self.operation not in operations:
            raise ValueError(f"operation {self.operation!r} is invalid for {self.category}")
        if self.unit not in units:
            raise ValueError(f"unit {self.unit!r} is invalid for {self.category}")
        if self.scope not in scopes:
            raise ValueError(f"scope {self.scope!r} is invalid for {self.category}")
        if isinstance(self.value, str) and not self.value.strip():
            raise ValueError("value must not be blank")
        specific_scope = self.scope in {
            "SPECIFIC_ORDERS",
            "SPECIFIC_CASHFLOW_MONTHS",
            "SPECIFIC_INVOICES",
        }
        # A live finance condition may name its rows ("BANKPROD-003") or apply
        # to every candidate row the Decision stage can still choose from.
        optional_target_scope = self.scope in {"BANK_PRODUCT", "CREDIT_PROFILE"}
        if specific_scope and not self.target_record_ids:
            raise ValueError(
                "specific scopes require at least one target_record_id"
            )
        if (
            not specific_scope
            and not optional_target_scope
            and self.target_record_ids
        ):
            raise ValueError(
                "target_record_ids are only valid for specific scopes"
            )
        if self.category == "finance_condition":
            if self.target_field is None:
                raise ValueError(
                    "finance_condition requires target_field"
                )
            allowed_fields = (
                _BANK_PRODUCT_FIELDS
                if self.scope == "BANK_PRODUCT"
                else _CREDIT_PROFILE_FIELDS
            )
            if self.target_field not in allowed_fields:
                raise ValueError(
                    f"target_field {self.target_field!r} is invalid for "
                    f"scope {self.scope!r}"
                )
            if self.unit == "PERCENTAGE_POINTS" and self.target_field not in {
                "collateral_ratio",
                "annual_rate_or_fee",
                "processing_fee_rate",
                "eligibility_score",
            }:
                raise ValueError(
                    "PERCENTAGE_POINTS only applies to a ratio or rate field"
                )
        elif self.target_field is not None:
            raise ValueError(
                "target_field is only valid for finance_condition"
            )
        return self


class PlannerContractCandidate(StrictModel):
    """Compact, read-only contract identity exposed to the bootstrap turn."""

    contract_id: str = Field(min_length=1, max_length=100)
    customer_id: str | None = Field(default=None, max_length=100)
    customer_name: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=1_000)
    status: str | None = Field(default=None, max_length=100)


class PlannerContractPayload(StrictModel):
    """Contract-only branch emitted by the routed Planner."""

    contract_id: str | None = Field(default=None, max_length=100)
    contract_match_basis: ContractMatchBasis
    contract_source_text: str | None = Field(default=None, max_length=500)
    contract_confidence: float = Field(ge=0, le=1)
    changes: list[CrisisChange] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="before")
    @classmethod
    def default_source_text_to_the_matched_id(cls, data: Any) -> Any:
        """Fill the audit quote from the matched id when the model omits it.

        ``contract_source_text`` records which words picked the contract. It is
        audit metadata, not a decision input, yet a missing one used to fail the
        whole turn: in six live runs the model left it out twice, and the Crisis
        Card entry returned 502. Failing the founder's card over a missing quote
        is out of proportion when the id, the changes and the confidence all
        arrived intact. ``contract_match_basis`` already states the id was the
        match, so echoing it keeps the trail honest.
        """
        if not isinstance(data, dict):
            return data
        contract_id = data.get("contract_id")
        if contract_id:
            # The model normalises "CON 004" to CON-004 reliably today, but that
            # is model behaviour, not a guarantee. Repeating it deterministically
            # costs nothing and removes a way for the run to fail on shape.
            contract_id = _normalize_record_id(str(contract_id))
            data = {**data, "contract_id": contract_id}
        source_text = data.get("contract_source_text")
        if contract_id and not str(source_text or "").strip():
            data = {**data, "contract_source_text": str(contract_id)}
        return data

    @model_validator(mode="after")
    def validate_contract_payload(self) -> "PlannerContractPayload":
        change_ids = [change.change_id for change in self.changes]
        if len(change_ids) != len(set(change_ids)):
            raise ValueError("change_id must be unique within a draft")
        if self.contract_id is None:
            if self.contract_match_basis != "AMBIGUOUS":
                raise ValueError("missing contract selection must be AMBIGUOUS")
            if "contract_id" not in self.missing_fields:
                raise ValueError("missing contract selection must include contract_id")
        elif self.contract_match_basis == "AMBIGUOUS":
            raise ValueError("selected contract cannot be AMBIGUOUS")
        elif self.contract_match_basis != "CURRENT_DRAFT":
            if not self.contract_source_text or not self.contract_source_text.strip():
                raise ValueError("selected contract requires source text")
        return self


class RoutedPlannerOutput(StrictModel):
    """One-call intent routing output shared by bootstrap and follow-up turns."""

    intent: PlannerIntent
    assistant_message: str = Field(min_length=1, max_length=500)
    contract_payload: PlannerContractPayload | None = None

    @model_validator(mode="after")
    def validate_route(self) -> "RoutedPlannerOutput":
        if self.intent == "GENERAL" and self.contract_payload is not None:
            raise ValueError("GENERAL output cannot contain contract_payload")
        if self.intent == "CONTRACT" and self.contract_payload is None:
            raise ValueError("CONTRACT output requires contract_payload")
        return self


class CrisisPlannerOutput(StrictModel):
    draft_id: str = Field(min_length=1, max_length=100)
    contract_id: str = Field(min_length=1, max_length=100)
    status: PlannerStatus
    assistant_message: str = Field(min_length=1, max_length=500)
    changes: list[CrisisChange] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list, max_length=8)
    requires_confirmation: bool = False

    @model_validator(mode="after")
    def validate_state(self) -> "CrisisPlannerOutput":
        change_ids = [change.change_id for change in self.changes]
        if len(change_ids) != len(set(change_ids)):
            raise ValueError("change_id must be unique within a draft")
        if self.status == "READY_FOR_CONFIRMATION":
            if not self.changes:
                raise ValueError("a ready draft must contain at least one change")
            if self.missing_fields:
                raise ValueError("a ready draft cannot contain missing fields")
            if not self.requires_confirmation:
                raise ValueError("a ready draft must require confirmation")
        elif self.status == "CONFIRMED":
            if not self.changes:
                raise ValueError("a confirmed draft must contain at least one change")
            if self.missing_fields:
                raise ValueError("a confirmed draft cannot contain missing fields")
            if self.requires_confirmation:
                raise ValueError("a confirmed draft cannot still require confirmation")
        elif self.requires_confirmation:
            raise ValueError("only a ready draft may require confirmation")
        return self


class PlannerOrderBaseline(StrictModel):
    order_id: str
    due_date: date | None = None
    status: str | None = None
    order_revenue: float | None = None
    estimated_cost: float | None = None


class PlannerInvoiceBaseline(StrictModel):
    invoice_id: str
    order_id: str
    due_date: date | None = None
    status: str | None = None
    invoice_amount: float | None = None
    paid_date: date | None = None


class PlannerFundingBaseline(StrictModel):
    credit_case_id: str
    request_type: str | None = None
    requested_amount: float | None = None
    tenor: str | None = None
    collateral_or_basis: str | None = None
    approval_status: str | None = None


class PlannerContractBaseline(StrictModel):
    contract_id: str
    description: str | None = None
    customer_id: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    status: str | None = None
    contract_value: float | None = None
    gross_margin: float | None = None
    payment_terms: str | None = None
    orders: list[PlannerOrderBaseline] = Field(default_factory=list)
    invoices: list[PlannerInvoiceBaseline] = Field(default_factory=list)
    funding_requests: list[PlannerFundingBaseline] = Field(default_factory=list)
    execution_baseline_session_id: int | None = Field(default=None, gt=0)
    execution_baseline_hash: str | None = Field(default=None, min_length=1)


class CrisisDraft(StrictModel):
    """Canonical normalized state persisted separately from conversation items."""

    output: CrisisPlannerOutput
    baseline: PlannerContractBaseline
    version: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class CreatePlannerDraftRequest(StrictModel):
    message: str = Field(min_length=1, max_length=4_000)


class PlannerMessageRequest(StrictModel):
    message: str = Field(min_length=1, max_length=4_000)


class PlannerChatRequest(StrictModel):
    message: str = Field(min_length=1, max_length=4_000)
    draft_id: str | None = Field(default=None, min_length=1, max_length=100)


class PlannerChatResponse(StrictModel):
    intent: PlannerIntent
    assistant_message: str = Field(min_length=1, max_length=500)
    draft: CrisisPlannerOutput | None = None


class PlannerResetResponse(StrictModel):
    draft_id: str
    reset: Literal[True] = True


PlannerExecutionStatus = Literal["RUNNING", "COMPLETE", "FAILED"]


class PlannerExecuteRequest(StrictModel):
    """Minimal execution input; changes always come from the confirmed draft."""

    baseline_session_id: int = Field(gt=0)


class PlannerScenarioExecutionResult(StrictModel):
    draft_id: str = Field(min_length=1, max_length=100)
    scenario_id: str = Field(min_length=1, max_length=100)
    baseline_session_id: int = Field(gt=0)
    scenario_session_id: int | None = Field(default=None, gt=0)
    graph_id: str = Field(min_length=1)
    calculators_run: list[str] = Field(min_length=1)
    status: PlannerExecutionStatus
    tool_called: Literal["create_crisis_scenario"] = "create_crisis_scenario"


class CrisisChangeAuditRecord(StrictModel):
    audit_id: int = Field(gt=0)
    scenario_id: str
    draft_id: str
    baseline_session_id: int = Field(gt=0)
    after_session_id: int | None = Field(default=None, gt=0)
    contract_id: str
    change_id: str
    crisis_field: str
    business_field: str
    target_table: str
    target_record_id: str
    target_column: str
    operation: str
    unit: str | None = None
    requested_value: object
    before_value: object
    after_value: object
    source_text: str
    parse_confidence: float = Field(ge=0, le=1)
    baseline_hash: str
    execution_status: PlannerExecutionStatus
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


__all__ = [
    "BankProductField",
    "ChangeCategory",
    "ChangeOperation",
    "ChangeScope",
    "ChangeUnit",
    "ConditionField",
    "ContractMatchBasis",
    "CreditProfileField",
    "CreatePlannerDraftRequest",
    "CrisisChange",
    "CrisisDraft",
    "CrisisPlannerOutput",
    "PlannerChatRequest",
    "PlannerChatResponse",
    "PlannerExecuteRequest",
    "PlannerExecutionStatus",
    "PlannerScenarioExecutionResult",
    "CrisisChangeAuditRecord",
    "PlannerContractPayload",
    "PlannerContractCandidate",
    "PlannerContractBaseline",
    "PlannerFundingBaseline",
    "PlannerInvoiceBaseline",
    "PlannerMessageRequest",
    "PlannerIntent",
    "PlannerOrderBaseline",
    "PlannerResetResponse",
    "PlannerStatus",
    "RoutedPlannerOutput",
]
