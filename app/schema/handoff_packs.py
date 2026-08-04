"""Strict public contracts shared by Finance, Risk, and Decision agents."""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Severity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class FinanceFeaturePack(StrictModel):
    """Contract-scoped handoff persisted in ``public.context.finance_pack``."""

    case_id: str
    contract_id: str
    company_id: str
    generated_at: datetime
    contract_name: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    transaction_risk_score: int | None = Field(default=None, ge=0, le=100)
    projected_closing_cash: float | None = None
    cash_reserve_minimum: float | None = None
    gross_margin: float | None = None
    document_sent_to_partner: bool | None = None
    contract_value: float | None = None
    requested_amount: float | None = None
    confidence_score: float | None = Field(default=None, ge=0, le=1)
    delivery_delay_days: int | None = Field(default=None, ge=0)
    # What the Crisis Card actually pushed back. A penalty clause bites on the
    # value of the late deliverable, so pricing it needs the record, not only the
    # number of days.
    delivery_slip_scope: Literal["CONTRACT", "ORDER"] | None = None
    delivery_slip_record_ids: list[str] = Field(default_factory=list)
    funding_need_type: Literal[
        "PERFORMANCE_BOND",
        "TRADE_FINANCE",
        "WORKING_CAPITAL",
        "RECEIVABLE_FINANCING",
    ] | None = None
    tenor: str | None = None
    customer_type: str | None = None
    supplier_docs: list[str] = Field(default_factory=list)
    receivable_list: list[str] = Field(default_factory=list)
    source_record_ids: list[str] = Field(default_factory=list)
    handoff_summary: str
    status: Literal["COMPLETE", "AWAITING_INPUT"] = "COMPLETE"
    finance_details: dict[str, Any] = Field(default_factory=dict)
    # What-if dòng tiền cho hợp đồng MỚI (chỉ có với hợp đồng upload). None nếu hợp
    # đồng đã nằm sẵn trong cashflow gốc.
    cash_impact: dict[str, Any] | None = None


class FinanceBatchPack(StrictModel):
    """All contract-scoped Finance packs produced in one pipeline run."""

    contract_ids: list[str] = Field(min_length=1)
    packs: list[FinanceFeaturePack] = Field(min_length=1)
    portfolio_analysis: dict[str, Any] = Field(default_factory=dict)
    # Immutable Finance calculator inputs persisted with the authoritative
    # context handoff. Empty defaults allow historical context rows to load;
    # new Finance runs always populate both fields before persistence.
    baseline_inputs: dict[str, Any] = Field(default_factory=dict)
    baseline_metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_contracts(self) -> "FinanceBatchPack":
        observed = [pack.contract_id for pack in self.packs]
        if observed != self.contract_ids:
            raise ValueError("FinanceBatchPack packs must match contract_ids in order")
        if len(observed) != len(set(observed)):
            raise ValueError("FinanceBatchPack contains duplicate contracts")
        return self


class PipelineHandoff(StrictModel):
    """The only payload allowed to cross an SDK handoff boundary."""

    session_id: int = Field(gt=0)


class RiskAlert(StrictModel):
    """Masked alert included in a Risk Pack."""

    alert_id: str
    alert_date: date | None = None
    alert_type: str | None = None
    related_record: str | None = None
    severity: Severity | None = None
    risk_score: int | None = Field(default=None, ge=0, le=100)
    description: str | None = None
    recommended_action: str | None = None


class RiskFinding(StrictModel):
    rule_id: str
    risk_type: str
    severity: Severity
    trigger_condition: str
    required_action: str
    owner_agent: str
    source_table: str
    record_id: str
    observed_metric: str
    observed_value: str
    comparison_operator: str
    comparison_value: str
    human_approval_required: bool


class ObservedMetric(StrictModel):
    metric: str
    value: str | int | float | bool | None = None


class StatedAssumption(StrictModel):
    """One modelling assumption the founder must read before trusting a number.

    The workbook leaves some facts unobservable, so a rule can only be scored by
    assuming something. Recording that as data rather than burying it in prose
    lets the dashboard list it, diff it before/after, and point at the exact rule
    it governs.
    """

    assumption_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    basis: str = Field(min_length=1, description="Dữ liệu nào thiếu nên phải giả định.")
    affects: list[str] = Field(
        default_factory=list,
        description="Rule id hoặc tên chỉ số chịu ảnh hưởng của giả định này.",
    )
    source_sheets: list[str] = Field(default_factory=list)


class RuleEvaluation(StrictModel):
    rule_id: str
    scope: Literal["CONTRACT", "PORTFOLIO"] = "CONTRACT"
    status: Literal[
        "TRIGGERED",
        "NOT_TRIGGERED",
        "INSUFFICIENT_EVIDENCE",
        "NOT_APPLICABLE",
        "RULE_CONFIGURATION_ERROR",
        "RULE_INACTIVE",
    ]
    owner_agent: str = ""
    severity: Severity | None = None
    observed_value: str | None = None
    required_action: str = ""
    findings: list[RiskFinding] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    evidence_sources: list[str] = Field(default_factory=list)
    evidence_paths: list[str] = Field(default_factory=list)
    evidence_scope: str | None = None
    evidence_record_ids: list[str] = Field(default_factory=list)
    observed_metrics: list[ObservedMetric] = Field(default_factory=list)
    comparison_operator: str | None = None
    comparison_value: str | None = None
    message: str = ""
    # Repeated on the rule, not only on the pack, so the dashboard can mark the
    # exact rule whose number rests on an assumption.
    assumptions: list[StatedAssumption] = Field(default_factory=list)


class RiskAlertMatch(StrictModel):
    alert: RiskAlert
    matched_rule_ids: list[str] = Field(default_factory=list)
    match_basis: Literal["RELATED_RECORD", "EXACT_RISK_TYPE", "UNMAPPED"]


class ProposedAlert(StrictModel):
    """Alert proposed by the agent when a triggered rule has no matching alert in
    the organizer-provided alert table. Always flagged for human review."""

    proposed_alert_id: str
    rule_id: str
    risk_type: str
    severity: Severity | None = None
    recommended_action: str = ""
    reason_for_proposal: str = ""
    related_records: list[str] = Field(default_factory=list)
    requires_human_review: Literal[True] = True
    alert_source: Literal["AGENT_PROPOSED"] = "AGENT_PROPOSED"


class MaskedField(StrictModel):
    """One field masked at egress. Carries only the masked form, never the raw value."""

    field_name: str
    classification: str
    masked_value: str


class MaskedDataSummary(StrictModel):
    masking_applied: bool = True
    masking_policy_source: str = "20_DATA_CLASS"
    masked_fields: list[MaskedField] = Field(default_factory=list)


DELIVERY_ON_TIME_ASSUMPTION = StatedAssumption(
    assumption_id="DELIVERY_ON_TIME_BASELINE",
    statement=(
        "06_ORDERS không ghi ngày giao thực tế. Hệ thống giả định các đơn giao "
        "đúng hạn cam kết, nên độ trễ nền bằng 0; mọi độ trễ chỉ đến từ dữ kiện "
        "được công bố trên Crisis Card."
    ),
    basis=(
        "06_ORDERS chỉ có order_date, due_date và status; không có cột ngày giao "
        "hay ngày nghiệm thu thực tế."
    ),
    affects=["RR-007", "delivery_delay_days"],
    source_sheets=["06_ORDERS"],
)

PENALTY_RATE_ONE_OFF_ASSUMPTION = StatedAssumption(
    assumption_id="PENALTY_RATE_ONE_OFF",
    statement=(
        "02_OPC_PROFILE cho tỷ lệ phạt chậm giao nhưng không quy định tính trên "
        "cơ sở nào và theo đơn vị thời gian nào. Hệ thống áp một lần trên giá "
        "trị của phần bị giao trễ, không nhân theo số ngày: doanh thu của các "
        "đơn hàng bị dời, hoặc giá trị hợp đồng khi chính ngày kết thúc hợp "
        "đồng bị dời."
    ),
    basis=(
        "02_OPC_PROFILE.late_delivery_penalty_rate không kèm định nghĩa cơ sở "
        "tính hay đơn vị thời gian."
    ),
    affects=["RR-007", "late_delivery_penalty_exposure"],
    source_sheets=["02_OPC_PROFILE", "04_CONTRACTS", "06_ORDERS"],
)


class RiskPackSummary(StrictModel):
    total_rules_triggered: int
    triggered_rule_ids: list[str] = Field(default_factory=list)
    total_alerts_detected: int
    total_proposed_alerts: int
    unmapped_rule_ids: list[str] = Field(default_factory=list)
    highest_severity: Severity | None = None
    highest_contract_triggered_severity: Severity | None = None
    highest_portfolio_triggered_severity: Severity | None = None
    human_review_required: bool
    triggered_rule_approval_required: bool = False
    manual_evidence_review_required: bool = False


class RiskPack(StrictModel):
    """Handoff from Risk Agent to Decision & Partner Agent."""

    case_id: str
    contract_id: str
    generated_at: datetime
    risk_assessment_status: Literal["COMPLETE", "INCOMPLETE"] = "COMPLETE"
    overall_risk_level: Severity | None = None
    review_priority: Severity | None = None
    rule_evaluations: list[RuleEvaluation]
    triggered_rule_ids: list[str]
    contract_triggered_rule_ids: list[str] = Field(default_factory=list)
    portfolio_triggered_rule_ids: list[str] = Field(default_factory=list)
    highest_contract_triggered_severity: Severity | None = None
    highest_portfolio_triggered_severity: Severity | None = None
    alerts: list[RiskAlertMatch] = Field(default_factory=list)
    proposed_alerts: list[ProposedAlert] = Field(default_factory=list)
    required_actions: list[str] = Field(default_factory=list)
    insufficient_evidence: list[str] = Field(default_factory=list)
    rule_configuration_error_ids: list[str] = Field(default_factory=list)
    portfolio_transaction_approval_required: bool = False
    portfolio_transaction_approval_object_ids: list[str] = Field(
        default_factory=list
    )
    triggered_rule_approval_required: bool = False
    manual_evidence_review_required: bool = False
    # Compatibility-only input for historical context rows. New serialized
    # packs use the two unambiguous fields above.
    human_approval_required: SkipJsonSchema[bool] = Field(default=False, exclude=True)
    masked_data: MaskedDataSummary | None = None
    # Only the assumptions this run actually relied on. An assumption that never
    # governed a number must not appear, or the list stops meaning anything.
    assumptions: list[StatedAssumption] = Field(default_factory=list)
    summary: RiskPackSummary | None = None
    handoff_summary: str
    decision_made_by_risk_agent: Literal[False] = False


class RiskBatchPack(StrictModel):
    """Risk results for every Finance case in the same pipeline run."""

    contract_ids: list[str] = Field(min_length=1)
    packs: list[RiskPack] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_contracts(self) -> "RiskBatchPack":
        observed = [pack.contract_id for pack in self.packs]
        if observed != self.contract_ids:
            raise ValueError("RiskBatchPack packs must match contract_ids in order")
        if len(observed) != len(set(observed)):
            raise ValueError("RiskBatchPack contains duplicate contracts")
        return self


__all__ = [
    "FinanceFeaturePack",
    "FinanceBatchPack",
    "MaskedDataSummary",
    "MaskedField",
    "ObservedMetric",
    "PipelineHandoff",
    "ProposedAlert",
    "RiskAlert",
    "RiskAlertMatch",
    "RiskFinding",
    "RiskPack",
    "RiskBatchPack",
    "RiskPackSummary",
    "RuleEvaluation",
    "Severity",
    "StrictModel",
]
