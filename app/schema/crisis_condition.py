"""Contracts for ``finance_condition_change`` overlays.

Sheet ``17_CRISIS_CARD_TEMPLATE`` routes this crisis field to the Decision &
Partner agent: the announced rate, fee or collateral moves a *commercial term*
on a bank product or credit profile, not a Finance calculator input.  These
changes therefore never enter ``FinanceCrisisChange``; they are applied as a
run-local overlay on the scenario snapshot that Decision reads.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from app.schema.calculation_graph import ChangeOperation
from app.schema.handoff_packs import StrictModel


ConditionTarget = Literal["BANK_PRODUCT", "CREDIT_PROFILE"]

BANK_PRODUCT_NUMERIC_FIELDS: frozenset[str] = frozenset(
    (
        "collateral_ratio",
        "annual_rate_or_fee",
        "processing_fee_rate",
        "minimum_amount",
    )
)
CREDIT_PROFILE_NUMERIC_FIELDS: frozenset[str] = frozenset(
    ("requested_amount", "eligibility_score")
)
CREDIT_PROFILE_TEXT_FIELDS: frozenset[str] = frozenset(
    ("tenor", "collateral_or_basis")
)

_RATIO_FIELDS: frozenset[str] = frozenset(
    (
        "collateral_ratio",
        "annual_rate_or_fee",
        "processing_fee_rate",
        "eligibility_score",
    )
)


class CrisisConditionChange(StrictModel):
    """One resolved change to a funding condition Decision can still choose."""

    change_id: str = Field(min_length=1)
    planner_change_id: str | None = Field(default=None, min_length=1)
    target: ConditionTarget
    # Empty means "every row Decision may still select in this run": the whole
    # bank-product catalog, or the contract's own credit profile.
    target_record_ids: list[str] = Field(default_factory=list)
    target_field: str = Field(min_length=1)
    operation: ChangeOperation
    value: str | int | float
    unit: str | None = None
    source_text: str | None = None
    parse_confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_field_for_target(self) -> "CrisisConditionChange":
        allowed = (
            BANK_PRODUCT_NUMERIC_FIELDS
            if self.target == "BANK_PRODUCT"
            else CREDIT_PROFILE_NUMERIC_FIELDS | CREDIT_PROFILE_TEXT_FIELDS
        )
        if self.target_field not in allowed:
            raise ValueError(
                f"target_field {self.target_field!r} is not a "
                f"{self.target} condition"
            )
        numeric_field = self.target_field not in CREDIT_PROFILE_TEXT_FIELDS
        if not numeric_field and self.operation is not ChangeOperation.REPLACE:
            raise ValueError(
                f"{self.target_field} only supports operation=REPLACE"
            )
        if numeric_field and self.operation is ChangeOperation.REPLACE:
            raise ValueError(
                f"{self.target_field} cannot be replaced with text"
            )
        if (
            str(self.unit or "").strip().upper() == "PERCENTAGE_POINTS"
            and self.target_field not in _RATIO_FIELDS
        ):
            raise ValueError(
                "PERCENTAGE_POINTS only applies to a ratio or rate field"
            )
        normalized = [value.strip() for value in self.target_record_ids]
        if any(not value for value in normalized):
            raise ValueError("target_record_ids must not contain blank values")
        if len(normalized) != len(set(normalized)):
            raise ValueError("target_record_ids must be unique")
        return self


class CrisisConditionOutcome(StrictModel):
    """Before/after evidence for one applied condition change."""

    change_id: str = Field(min_length=1)
    planner_change_id: str | None = None
    target: ConditionTarget
    record_id: str = Field(min_length=1)
    target_field: str = Field(min_length=1)
    before_value: str | int | float | None = None
    after_value: str | int | float | None = None


__all__ = [
    "BANK_PRODUCT_NUMERIC_FIELDS",
    "CREDIT_PROFILE_NUMERIC_FIELDS",
    "CREDIT_PROFILE_TEXT_FIELDS",
    "ConditionTarget",
    "CrisisConditionChange",
    "CrisisConditionOutcome",
]
