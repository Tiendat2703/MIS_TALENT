"""Graph-aware orchestration for immutable Finance Crisis scenarios.

``public.context`` is the authoritative baseline for both the calculation
graph and Crisis replay.  Agent execution logs are deliberately not read here:
they describe how a stage ran, while the typed handoff packs in one context row
describe the governed result that downstream stages are allowed to consume.
"""

from __future__ import annotations

from copy import deepcopy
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
from app.schema.crisis_condition import CrisisConditionOutcome
from app.schema.crisis_scope import ScopeCrisisOutcome
from app.schema.crisis_scenario import (
    CrisisBatchScenarioCreateRequest,
    CrisisBatchScenarioEnvelope,
    CrisisExecution,
    CrisisImpactRequest,
    CrisisScenarioCreateRequest,
    CrisisScenarioEnvelope,
    CrisisTraceStep,
)
from app.schema.finance_crisis import (
    FinanceCrisisBatchRequest,
    FinanceCrisisRequest,
)
from app.service.calculation_graph_service import (
    get_impacted_nodes_from_pack,
    parse_calculation_graph_from_context,
)
from app.service.crisis_condition_service import (
    BANK_PRODUCT_SECTION,
    CREDIT_PROFILE_SECTION,
    apply_condition_changes,
    resolve_condition_sections,
)
from app.service.finance_crisis_service import (
    recalculate_finance_crisis,
    recalculate_finance_crisis_batch,
)
from app.service.credit_profile import load_contract_credit_profiles
from app.service.crisis_trace_stream import publish_step
from app.service.finance_scenario_pack_service import (
    build_scenario_finance_pack,
)
from app.tools.DecisionAgent.GetBankProduct import load_bank_product_catalog
from app.tools.writeLogs import verify_finance_baseline_snapshot


def _append_trace(
    steps: list[CrisisTraceStep],
    *,
    stage: str,
    component: str,
    status: str = "COMPLETE",
    details: Mapping[str, Any] | None = None,
) -> None:
    step = CrisisTraceStep(
        sequence=len(steps) + 1,
        stage=stage,
        component=component,
        status=status,
        occurred_at=datetime.now(UTC),
        details=dict(details or {}),
    )
    steps.append(step)
    # Let a subscribed caller watch the run instead of waiting for the envelope.
    publish_step(step.model_dump(mode="json"))


def _merge_graph_impacts(
    impacts: list[tuple[str, str, dict[str, Any]]],
) -> dict[str, Any]:
    """Union per-change graph closures without losing their provenance."""

    if not impacts:
        raise ValueError("At least one graph impact is required")

    graph_ids = {impact["graph_id"] for _, _, impact in impacts}
    session_ids = {
        impact["baseline_session_id"] for _, _, impact in impacts
    }
    if len(graph_ids) != 1 or len(session_ids) != 1:
        raise ValueError("Batch graph impacts do not share one baseline")

    changed_nodes: list[dict[str, Any]] = []
    by_change: list[dict[str, Any]] = []
    impacted_by_id: dict[str, dict[str, Any]] = {}
    calculators: set[str] = set()

    for change_id, target_key, impact in impacts:
        changed_node = dict(impact["changed_node"])
        changed_node["change_id"] = change_id
        changed_nodes.append(changed_node)
        calculators.update(impact["required_calculators"])
        by_change.append({
            "change_id": change_id,
            "target_key": target_key,
            "changed_node": impact["changed_node"],
            "impacted_nodes": impact["impacted_nodes"],
            "required_calculators": impact["required_calculators"],
        })

        for node in impact["impacted_nodes"]:
            node_id = str(node["node_id"])
            existing = impacted_by_id.get(node_id)
            if existing is None:
                merged = deepcopy(node)
                merged["source_change_ids"] = [change_id]
                merged["source_target_keys"] = [target_key]
                impacted_by_id[node_id] = merged
                continue

            existing["depth"] = min(
                int(existing["depth"]),
                int(node["depth"]),
            )
            if change_id not in existing["source_change_ids"]:
                existing["source_change_ids"].append(change_id)
            if target_key not in existing["source_target_keys"]:
                existing["source_target_keys"].append(target_key)

    impacted_nodes = list(impacted_by_id.values())
    impacted_nodes.sort(
        key=lambda item: (int(item["depth"]), str(item["node_id"]))
    )
    return {
        "graph_id": next(iter(graph_ids)),
        "baseline_session_id": next(iter(session_ids)),
        "changed_nodes": changed_nodes,
        "by_change": by_change,
        "impacted_nodes": impacted_nodes,
        "required_calculators": sorted(calculators),
    }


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

    execution_steps: list[CrisisTraceStep] = []
    record = _context_record(
        request.baseline_session_id,
        supplied_record=context_record,
        supplied_payload=context_payload,
    )
    context_source = (
        "CALLER_SUPPLIED_CONTEXT_RECORD"
        if context_record is not None
        else (
            "CALLER_SUPPLIED_CONTEXT_PAYLOAD"
            if context_payload is not None
            else "PUBLIC_CONTEXT_DATABASE"
        )
    )
    _append_trace(
        execution_steps,
        stage="LOAD_CONTEXT",
        component=(
            "app.service.crisis_scenario_service._context_record"
        ),
        details={
            "authoritative_source": "public.context",
            "context_delivery": context_source,
            "session_id": record.session_id,
            "contract_ids": record.finance_pack.contract_ids,
            "risk_pack_present": record.risk_pack is not None,
            "decision_pack_present": record.decision_pack is not None,
        },
    )

    baseline_inputs, baseline_metadata = _finance_baseline(record)
    _append_trace(
        execution_steps,
        stage="VERIFY_BASELINE",
        component=(
            "app.tools.writeLogs.verify_finance_baseline_snapshot"
        ),
        details={
            **baseline_metadata,
            "record_counts": {
                key: len(value)
                for key, value in baseline_inputs.items()
                if isinstance(value, list)
            },
        },
    )

    graph = _build_graph(record, request.graph_id)
    _append_trace(
        execution_steps,
        stage="BUILD_GRAPH",
        component=(
            "app.service.calculation_graph_service."
            "parse_calculation_graph_from_context"
        ),
        details={
            "graph_id": graph.graph_id,
            "graph_mode": "CONTEXT_IN_MEMORY",
            "node_count": len(graph.nodes),
            "edge_count": len(graph.edges),
        },
    )
    graph_impact = get_impacted_nodes_from_pack(
        graph,
        request.change.target_key,
        max_depth=request.max_depth,
    )
    _append_trace(
        execution_steps,
        stage="QUERY_GRAPH_IMPACT",
        component=(
            "app.service.calculation_graph_service."
            "get_impacted_nodes_from_pack"
        ),
        details={
            "target_key": request.change.target_key,
            "query_mode": "CONTEXT_IN_MEMORY",
            "impacted_node_count": len(graph_impact["impacted_nodes"]),
            "impacted_keys": [
                node["canonical_key"]
                for node in graph_impact["impacted_nodes"]
            ],
            "required_calculators": graph_impact["required_calculators"],
        },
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
    _append_trace(
        execution_steps,
        stage="RECALCULATE_FINANCE",
        component=(
            "app.service.finance_crisis_service."
            "recalculate_finance_crisis"
        ),
        details={
            "execution_mode": finance_result.execution_mode,
            "finance_sdk_agent_called": (
                finance_result.finance_sdk_agent_called
            ),
            "calculators_run": finance_result.calculators_run,
            "calculation_step_count": len(
                finance_result.calculation_trace
            ),
            "target_before": finance_result.before.target_value,
            "target_after": finance_result.after.target_value,
            "target_delta": finance_result.deltas.target_value,
            "requires_confirmation": (
                finance_result.requires_confirmation
            ),
        },
    )

    graph_calculators = set(graph_impact["required_calculators"])
    calculators_run = set(finance_result.calculators_run)
    missing_calculators = sorted(graph_calculators - calculators_run)
    if missing_calculators:
        raise RuntimeError(
            "Finance Crisis recalculation did not run graph-required calculators: "
            + ", ".join(missing_calculators)
        )
    _append_trace(
        execution_steps,
        stage="VERIFY_CALCULATOR_COVERAGE",
        component=(
            "app.service.crisis_scenario_service."
            "create_crisis_scenario"
        ),
        details={
            "required_calculators": sorted(graph_calculators),
            "calculators_run": sorted(calculators_run),
            "missing_calculators": [],
        },
    )

    scenario_id = (
        request.scenario_id
        or f"CRISIS-{uuid4().hex.upper()}"
    )
    _append_trace(
        execution_steps,
        stage="PERSIST_SCENARIO",
        component=(
            "app.database.crisis_scenario_store.save_crisis_scenario"
        ),
        status="COMPLETE" if persist else "SKIPPED",
        details={
            "persist_requested": persist,
            "destination": 'public.context."FinanceChange"',
            "scenario_id": scenario_id,
        },
    )
    envelope = CrisisScenarioEnvelope(
        scenario_id=scenario_id,
        status=(
            "REQUIRES_CONFIRMATION"
            if finance_result.requires_confirmation
            else "COMPLETE"
        ),
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        created_at=datetime.now(UTC),
        baseline_metadata=baseline_metadata,
        change=request.change,
        graph_impact=graph_impact,
        finance_result=finance_result,
        execution=CrisisExecution(steps=execution_steps),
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


def create_crisis_batch_scenario(
    request: CrisisBatchScenarioCreateRequest | Mapping[str, Any],
    *,
    context_record: PipelineContextRecord | None = None,
    context_payload: Mapping[str, Any] | None = None,
    persist: bool = True,
) -> CrisisBatchScenarioEnvelope:
    """Apply multiple Finance changes atomically and persist one scenario."""

    if not isinstance(request, CrisisBatchScenarioCreateRequest):
        request = CrisisBatchScenarioCreateRequest.model_validate(request)

    execution_steps: list[CrisisTraceStep] = []
    record = _context_record(
        request.baseline_session_id,
        supplied_record=context_record,
        supplied_payload=context_payload,
    )
    context_source = (
        "CALLER_SUPPLIED_CONTEXT_RECORD"
        if context_record is not None
        else (
            "CALLER_SUPPLIED_CONTEXT_PAYLOAD"
            if context_payload is not None
            else "PUBLIC_CONTEXT_DATABASE"
        )
    )
    _append_trace(
        execution_steps,
        stage="LOAD_CONTEXT",
        component=(
            "app.service.crisis_scenario_service._context_record"
        ),
        details={
            "authoritative_source": "public.context",
            "context_delivery": context_source,
            "session_id": record.session_id,
            "contract_ids": record.finance_pack.contract_ids,
            "risk_pack_present": record.risk_pack is not None,
            "decision_pack_present": record.decision_pack is not None,
            "change_count": len(request.changes),
        },
    )

    baseline_inputs, baseline_metadata = _finance_baseline(record)
    if (
        request.baseline_hash is not None
        and request.baseline_hash
        != baseline_metadata["source_snapshot_hash"]
    ):
        raise ValueError(
            "baseline_hash does not match the selected Finance baseline"
        )
    condition_outcomes: list[CrisisConditionOutcome] = []
    scope_outcomes: list[ScopeCrisisOutcome] = []
    if request.condition_changes:
        sections = resolve_condition_sections(
            baseline_inputs,
            record.finance_pack.contract_ids,
            load_products=load_bank_product_catalog,
            load_profiles=load_contract_credit_profiles,
        )
        overridden, condition_outcomes = apply_condition_changes(
            sections,
            request.condition_changes,
        )
        # The overlay travels inside the scenario snapshot, so Risk, Decision
        # and every replay of this scenario read the announced conditions.
        baseline_inputs[BANK_PRODUCT_SECTION] = overridden[
            BANK_PRODUCT_SECTION
        ]
        baseline_inputs[CREDIT_PROFILE_SECTION] = overridden[
            CREDIT_PROFILE_SECTION
        ]
        _append_trace(
            execution_steps,
            stage="APPLY_FINANCE_CONDITIONS",
            component=(
                "app.service.crisis_condition_service."
                "apply_condition_changes"
            ),
            details={
                "change_count": len(request.condition_changes),
                "outcome_count": len(condition_outcomes),
                "downstream_owner": "DECISION",
                "outcomes": [
                    outcome.model_dump(mode="json")
                    for outcome in condition_outcomes
                ],
            },
        )
    if request.scope_changes:
        for change in request.scope_changes:
            if change.contract_id not in record.finance_pack.contract_ids:
                raise ValueError(
                    "scope change contract is outside the selected baseline"
                )
            before = change.before_value
            after = change.after_value
            delta = (
                float(after) - float(before)
                if change.unit == "QUANTITY"
                else None
            )
            scope_outcomes.append(
                ScopeCrisisOutcome(
                    change_id=change.change_id,
                    planner_change_id=change.planner_change_id,
                    contract_id=change.contract_id,
                    target_metric=change.target_metric,
                    before_value=before,
                    after_value=after,
                    delta=delta,
                )
            )
        # This is scenario context, not organizer master data. Keeping it in
        # baseline_inputs makes the before/after fact available to every
        # downstream agent without inventing province or order rows.
        baseline_inputs["scope_changes"] = [
            outcome.model_dump(mode="json") for outcome in scope_outcomes
        ]
        _append_trace(
            execution_steps,
            stage="APPLY_SCOPE_CHANGES",
            component="app.service.crisis_scenario_service",
            details={
                "change_count": len(request.scope_changes),
                "outcomes": baseline_inputs["scope_changes"],
                "financial_rows_created": False,
                "risk_rule_added": False,
            },
        )
    _append_trace(
        execution_steps,
        stage="VERIFY_BASELINE",
        component=(
            "app.tools.writeLogs.verify_finance_baseline_snapshot"
        ),
        details={
            **baseline_metadata,
            "record_counts": {
                key: len(value)
                for key, value in baseline_inputs.items()
                if isinstance(value, list)
            },
        },
    )

    graph = _build_graph(record, request.graph_id)
    _append_trace(
        execution_steps,
        stage="BUILD_GRAPH",
        component=(
            "app.service.calculation_graph_service."
            "parse_calculation_graph_from_context"
        ),
        details={
            "graph_id": graph.graph_id,
            "graph_mode": "CONTEXT_IN_MEMORY",
            "node_count": len(graph.nodes),
            "edge_count": len(graph.edges),
        },
    )

    per_change_impacts: list[tuple[str, str, dict[str, Any]]] = []
    for change in request.changes:
        impact = get_impacted_nodes_from_pack(
            graph,
            change.target_key,
            max_depth=request.max_depth,
        )
        per_change_impacts.append(
            (change.change_id, change.target_key, impact)
        )
        _append_trace(
            execution_steps,
            stage="QUERY_GRAPH_IMPACT",
            component=(
                "app.service.calculation_graph_service."
                "get_impacted_nodes_from_pack"
            ),
            details={
                "change_id": change.change_id,
                "target_key": change.target_key,
                "query_mode": "CONTEXT_IN_MEMORY",
                "impacted_node_count": len(impact["impacted_nodes"]),
                "impacted_keys": [
                    node["canonical_key"]
                    for node in impact["impacted_nodes"]
                ],
                "required_calculators": impact[
                    "required_calculators"
                ],
            },
        )

    graph_impact = (
        _merge_graph_impacts(per_change_impacts)
        if per_change_impacts
        else {
            # A condition-only scenario seeds no Finance node: it moves terms
            # the Decision stage reads, so no calculator is required.
            "graph_id": graph.graph_id,
            "baseline_session_id": request.baseline_session_id,
            "changed_nodes": [],
            "by_change": [],
            "impacted_nodes": [],
            "required_calculators": [],
        }
    )
    _append_trace(
        execution_steps,
        stage="MERGE_GRAPH_IMPACTS",
        component=(
            "app.service.crisis_scenario_service."
            "_merge_graph_impacts"
        ),
        details={
            "changed_node_count": len(graph_impact["changed_nodes"]),
            "impacted_node_count": len(graph_impact["impacted_nodes"]),
            "required_calculators": graph_impact[
                "required_calculators"
            ],
        },
    )

    finance_request = FinanceCrisisBatchRequest(
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        changes=request.changes,
        allow_stacked_cost_effects=(
            request.allow_stacked_cost_effects
        ),
    )
    finance_result = recalculate_finance_crisis_batch(
        finance_request,
        baseline_inputs=baseline_inputs,
    )
    _append_trace(
        execution_steps,
        stage="RECALCULATE_FINANCE",
        component=(
            "app.service.finance_crisis_service."
            "recalculate_finance_crisis_batch"
        ),
        details={
            "execution_mode": finance_result.execution_mode,
            "finance_sdk_agent_called": (
                finance_result.finance_sdk_agent_called
            ),
            "calculators_run": finance_result.calculators_run,
            "calculation_step_count": len(
                finance_result.calculation_trace
            ),
            "stacked_cost_effects_applied": (
                finance_result.stacked_cost_effects_applied
            ),
            "requires_confirmation": (
                finance_result.requires_confirmation
            ),
            "changes": [
                {
                    "change_id": outcome.change_id,
                    "target_key": outcome.target_key,
                    "baseline_before": outcome.baseline_before,
                    "change_after": outcome.change_after,
                    "change_delta": outcome.change_delta,
                    "scenario_after": outcome.scenario_after,
                }
                for outcome in finance_result.changes
            ],
        },
    )

    graph_calculators = set(graph_impact["required_calculators"])
    calculators_run = set(finance_result.calculators_run)
    missing_calculators = sorted(graph_calculators - calculators_run)
    if missing_calculators:
        raise RuntimeError(
            "Finance Crisis recalculation did not run graph-required calculators: "
            + ", ".join(missing_calculators)
        )
    _append_trace(
        execution_steps,
        stage="VERIFY_CALCULATOR_COVERAGE",
        component=(
            "app.service.crisis_scenario_service."
            "create_crisis_batch_scenario"
        ),
        details={
            "required_calculators": sorted(graph_calculators),
            "calculators_run": sorted(calculators_run),
            "missing_calculators": [],
        },
    )

    scenario_id = request.scenario_id or f"CRISIS-{uuid4().hex.upper()}"
    finance_pack = build_scenario_finance_pack(
        record.finance_pack,
        finance_result,
        scenario_id,
    )
    _append_trace(
        execution_steps,
        stage="BUILD_FINANCE_PACK",
        component=(
            "app.service.finance_scenario_pack_service."
            "build_scenario_finance_pack"
        ),
        details={
            "scenario_id": scenario_id,
            "baseline_hash": baseline_metadata["source_snapshot_hash"],
            "scenario_hash": finance_pack.baseline_metadata[
                "source_snapshot_hash"
            ],
            "contract_ids": finance_pack.contract_ids,
        },
    )
    _append_trace(
        execution_steps,
        stage="PERSIST_SCENARIO",
        component=(
            "app.database.crisis_scenario_store.save_crisis_scenario"
        ),
        status="COMPLETE" if persist else "SKIPPED",
        details={
            "persist_requested": persist,
            "destination": 'public.context."FinanceChange"',
            "scenario_id": scenario_id,
            "scenario_kind": "BATCH",
            "change_count": len(request.changes),
        },
    )
    envelope = CrisisBatchScenarioEnvelope(
        scenario_id=scenario_id,
        status=(
            "REQUIRES_CONFIRMATION"
            if finance_result.requires_confirmation
            else "COMPLETE"
        ),
        baseline_session_id=request.baseline_session_id,
        graph_id=request.graph_id,
        created_at=datetime.now(UTC),
        input_source=request.input_source,
        baseline_metadata=baseline_metadata,
        changes=request.changes,
        condition_changes=request.condition_changes,
        condition_outcomes=condition_outcomes,
        scope_changes=request.scope_changes,
        scope_outcomes=scope_outcomes,
        graph_impact=graph_impact,
        finance_result=finance_result,
        calculators_run=finance_result.calculators_run,
        calculation_trace=[
            item.model_dump(mode="json")
            for item in finance_result.calculation_trace
        ],
        finance_pack=finance_pack,
        execution=CrisisExecution(steps=execution_steps),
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
    "create_crisis_batch_scenario",
    "create_crisis_scenario",
    "list_crisis_scenarios",
    "load_crisis_scenario",
    "preview_crisis_impact",
]
