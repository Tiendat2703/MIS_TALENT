"""Graph-aware orchestration for immutable Finance Crisis scenarios.

``public.context`` is the authoritative baseline for both the calculation
graph and Crisis replay.  Agent execution logs are deliberately not read here:
they describe how a stage ran, while the typed handoff packs in one context row
describe the governed result that downstream stages are allowed to consume.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Mapping
from uuid import uuid4

from app.database.context_store import (
    PipelineContextRecord,
    load_pipeline_context,
)
from app.database.crisis_scenario_store import (
    list_crisis_scenarios,
    load_crisis_scenario,
    save_crisis_scenario,
)
from app.schema.crisis_scenario import (
    CrisisImpactRequest,
    CrisisScenarioCreateRequest,
    CrisisScenarioEnvelope,
)
from app.schema.finance_crisis import FinanceCrisisRequest
from app.service.calculation_graph_service import (
    get_impacted_nodes_from_pack,
    parse_calculation_graph_from_context,
)
from app.service.finance_crisis_service import recalculate_finance_crisis
from app.tools.writeLogs import verify_finance_baseline_snapshot


def _context_record(
    baseline_session_id: int,
    *,
    supplied_record: PipelineContextRecord | None,
    supplied_payload: Mapping[str, Any] | None,
) -> PipelineContextRecord:
    if supplied_record is not None and supplied_payload is not None:
        raise ValueError(
            "Provide only one of context_record or context_payload"
        )

    if supplied_record is not None:
        record = supplied_record
    elif supplied_payload is not None:
        record = PipelineContextRecord.model_validate(dict(supplied_payload))
    else:
        record = load_pipeline_context(baseline_session_id)

    if record.session_id != baseline_session_id:
        raise ValueError(
            "Context session_id does not match baseline_session_id: "
            f"context={record.session_id}, requested={baseline_session_id}"
        )
    if record.risk_pack is None:
        raise LookupError(
            f"RiskPack is missing from context session_id={baseline_session_id}"
        )
    if record.decision_pack is None:
        raise LookupError(
            f"DecisionPack is missing from context session_id={baseline_session_id}"
        )
    return record


def _finance_baseline(
    record: PipelineContextRecord,
) -> tuple[dict[str, Any], dict[str, Any]]:
    finance_payload = record.finance_pack.model_dump(mode="json")
    baseline_metadata = verify_finance_baseline_snapshot(finance_payload)
    baseline_inputs = finance_payload.get("baseline_inputs")
    if not isinstance(baseline_inputs, dict):
        # ``verify_finance_baseline_snapshot`` normally catches this first.
        # Keep this guard local so the Finance engine always receives a typed
        # object rather than relying on a cast.
        raise ValueError(
            "Context FinanceBatchPack does not contain baseline_inputs"
        )
    return baseline_inputs, baseline_metadata


def _build_graph(
    record: PipelineContextRecord,
    graph_id: str,
):
    pack = parse_calculation_graph_from_context(record)
    if pack.graph_id != graph_id:
        raise ValueError(
            "graph_id does not belong to the requested baseline: "
            f"expected={pack.graph_id}, received={graph_id}"
        )
    return pack


def _load_baseline(
    baseline_session_id: int,
    graph_id: str,
    *,
    context_record: PipelineContextRecord | None,
    context_payload: Mapping[str, Any] | None,
):
    record = _context_record(
        baseline_session_id,
        supplied_record=context_record,
        supplied_payload=context_payload,
    )
    baseline_inputs, baseline_metadata = _finance_baseline(record)
    graph = _build_graph(record, graph_id)
    return baseline_inputs, baseline_metadata, graph


def preview_crisis_impact(
    request: CrisisImpactRequest | Mapping[str, Any],
    *,
    context_record: PipelineContextRecord | None = None,
    context_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate the immutable baseline and return graph dependencies only."""

    if not isinstance(request, CrisisImpactRequest):
        request = CrisisImpactRequest.model_validate(request)
    _, baseline_metadata, graph = _load_baseline(
        request.baseline_session_id,
        request.graph_id,
        context_record=context_record,
        context_payload=context_payload,
    )
    impact = get_impacted_nodes_from_pack(
        graph,
        request.target_key,
        scope_id=request.scope_id,
        max_depth=request.max_depth,
    )
    impact["baseline_metadata"] = baseline_metadata
    return impact


def create_crisis_scenario(
    request: CrisisScenarioCreateRequest | Mapping[str, Any],
    *,
    context_record: PipelineContextRecord | None = None,
    context_payload: Mapping[str, Any] | None = None,
    persist: bool = True,
) -> CrisisScenarioEnvelope:
    """Query impact, apply one Finance change, recalculate, and persist a scenario."""

    if not isinstance(request, CrisisScenarioCreateRequest):
        request = CrisisScenarioCreateRequest.model_validate(request)

    baseline_inputs, baseline_metadata, graph = _load_baseline(
        request.baseline_session_id,
        request.graph_id,
        context_record=context_record,
        context_payload=context_payload,
    )
    graph_impact = get_impacted_nodes_from_pack(
        graph,
        request.change.target_key,
        max_depth=request.max_depth,
    )

    finance_request = FinanceCrisisRequest(
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        change=request.change,
    )
    finance_result = recalculate_finance_crisis(
        finance_request,
        baseline_inputs=baseline_inputs,
    )

    graph_calculators = set(graph_impact["required_calculators"])
    calculators_run = set(finance_result.calculators_run)
    missing_calculators = sorted(graph_calculators - calculators_run)
    if missing_calculators:
        raise RuntimeError(
            "Finance Crisis recalculation did not run graph-required calculators: "
            + ", ".join(missing_calculators)
        )

    scenario_id = (
        request.scenario_id
        or f"CRISIS-{uuid4().hex.upper()}"
    )
    envelope = CrisisScenarioEnvelope(
        scenario_id=scenario_id,
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        created_at=datetime.now(UTC),
        baseline_metadata=baseline_metadata,
        change=request.change,
        graph_impact=graph_impact,
        finance_result=finance_result,
    )
    if persist:
        save_crisis_scenario(
            scenario_id=scenario_id,
            baseline_session_id=request.baseline_session_id,
            graph_id=request.graph_id,
            request_payload=request,
            result_payload=envelope,
            status=envelope.status,
        )
    return envelope


__all__ = [
    "create_crisis_scenario",
    "list_crisis_scenarios",
    "load_crisis_scenario",
    "preview_crisis_impact",
]
