"""Scenario-only scope facts from sheet 17 of the organizer workbook."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from app.schema.calculation_graph import ChangeOperation
from app.schema.handoff_packs import StrictModel


ScopeMetric = Literal["number_of_provinces", "number_of_orders"]


class ScopeCrisisChange(StrictModel):
    change_id: str = Field(min_length=1)
    planner_change_id: str | None = Field(default=None, min_length=1)
    contract_id: str = Field(min_length=1)
    target_metric: ScopeMetric
    operation: ChangeOperation
    before_value: str | int | float
    after_value: str | int | float
    unit: Literal["TEXT", "QUANTITY"]
    source_text: str = Field(min_length=1)
    parse_confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def validate_values(self) -> "ScopeCrisisChange":
        if self.unit == "QUANTITY":
            for name, value in (
                ("before_value", self.before_value),
                ("after_value", self.after_value),
            ):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{name} must be numeric for QUANTITY")
                if value < 0:
                    raise ValueError(f"{name} cannot be negative")
        return self


class ScopeCrisisOutcome(StrictModel):
    change_id: str
    planner_change_id: str | None = None
    contract_id: str
    target_metric: ScopeMetric
    before_value: str | int | float
    after_value: str | int | float
    delta: float | None = None


__all__ = ["ScopeCrisisChange", "ScopeCrisisOutcome", "ScopeMetric"]
