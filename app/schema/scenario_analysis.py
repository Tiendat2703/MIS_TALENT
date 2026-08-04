"""Contracts for the Crisis before/after analysis shown under the compare view.

The dashboard already answers *what* the numbers are. A judge asks *why they
moved* and *why the recommendation did or did not follow*, which PUB-006 makes a
pass condition. This is that answer.

Two halves, deliberately separated:

* ``ScenarioChangeDossier`` is computed from the two stored packs. It is the
  evidence — every field that actually differs, discovered by walking the data
  rather than from a list of metrics someone remembered to add. A new kind of
  Crisis Card therefore appears in it without any code change.
* ``ScenarioAnalysis`` is what a model writes over that evidence. It is
  structured so the panel renders predictably and the model cannot wander, but
  every sentence inside is the model's own; a fixed template would read like a
  form letter and say nothing a reader could not already see.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from app.schema.handoff_packs import StrictModel


class DossierFieldChange(StrictModel):
    """One business field the Crisis Card moved, named in workbook terms."""

    label: str
    crisis_field: str | None = None
    target_column: str | None = None
    before: Any = None
    after: Any = None


class DossierMetricDelta(StrictModel):
    """One computed figure that moved because of those field changes."""

    key: str
    label: str
    before: float | int | str | None = None
    after: float | int | str | None = None
    delta: float | int | None = None
    unit: Literal["currency", "count", "days", "rate", "text"] = "text"


class DossierMetricHeld(StrictModel):
    """A named figure the scenario left exactly where it was.

    ``metric_deltas`` reports only what moved, which is right until nothing
    moves: the model is then handed an empty dossier and can only say the run
    quantified nothing, when in truth it quantified everything and none of it
    shifted. These carry the standing value so "unchanged at 710.000.000" can
    replace "could not be determined".
    """

    key: str
    label: str
    value: float | int | str | None = None
    unit: Literal["currency", "count", "days", "rate", "text"] = "text"


class DossierRuleShift(StrictModel):
    """A risk rule whose verdict, observed value or severity moved."""

    rule_id: str
    scope: str
    status_before: str | None = None
    status_after: str | None = None
    observed_before: str | None = None
    observed_after: str | None = None
    severity: str | None = None
    message_after: str | None = None


class DossierDecisionShift(StrictModel):
    field: str
    label: str
    before: str | None = None
    after: str | None = None


class DossierAssumptionShift(StrictModel):
    assumption_id: str
    statement: str
    presence: Literal["ADDED", "REMOVED", "UNCHANGED"]


class ScenarioChangeDossier(StrictModel):
    """Everything that differs between the baseline and the scenario."""

    scenario_id: str
    baseline_session_id: int
    contract_id: str | None = None
    announced_changes: list[DossierFieldChange] = Field(default_factory=list)
    metric_deltas: list[DossierMetricDelta] = Field(default_factory=list)
    # Named figures the scenario did not move, so "stayed the same" can be
    # stated with its value instead of read as missing evidence.
    metrics_held: list[DossierMetricHeld] = Field(default_factory=list)
    rule_shifts: list[DossierRuleShift] = Field(default_factory=list)
    decision_shifts: list[DossierDecisionShift] = Field(default_factory=list)
    assumption_shifts: list[DossierAssumptionShift] = Field(default_factory=list)
    # Ordered downstream reach of the announced change, read from the calculation
    # graph. Without it the model can list what moved but not say what caused
    # what, which is the difference between a table and an explanation.
    causal_chain: list[str] = Field(default_factory=list)
    # Facts the run could not quantify, so the model states the gap instead of
    # filling it in.
    unquantified: list[str] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.announced_changes
            or self.metric_deltas
            or self.rule_shifts
            or self.decision_shifts
        )


class AnalysisChangeNote(StrictModel):
    label: str
    before: str
    after: str
    why: str = Field(min_length=1)


class ScenarioAnalysis(StrictModel):
    """The written analysis rendered under the two Decision Cards."""

    headline: str = Field(min_length=1)
    what_changed: list[AnalysisChangeNote] = Field(default_factory=list)
    causal_chain: list[str] = Field(default_factory=list)
    decision_effect: str = Field(min_length=1)
    continue_contract: str = Field(min_length=1)
    financing_plan: str = Field(min_length=1)
    key_protection: str = Field(min_length=1)
    limits: list[str] = Field(default_factory=list)


class ScenarioAnalysisEnvelope(StrictModel):
    """What the endpoint returns, including the evidence behind the prose.

    ``analysis`` is null when the model could not be reached. The dossier still
    renders as a table, because a panel that shows the evidence without the prose
    is useful, and one that shows nothing is not.
    """

    scenario_id: str
    generated_at: str
    source: Literal["MODEL", "DOSSIER_ONLY"]
    dossier: ScenarioChangeDossier
    analysis: ScenarioAnalysis | None = None
    note: str | None = None


__all__ = [
    "AnalysisChangeNote",
    "DossierAssumptionShift",
    "DossierDecisionShift",
    "DossierFieldChange",
    "DossierMetricDelta",
    "DossierRuleShift",
    "ScenarioAnalysis",
    "ScenarioAnalysisEnvelope",
    "ScenarioChangeDossier",
]
