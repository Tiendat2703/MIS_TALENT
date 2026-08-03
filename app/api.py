from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
import asyncio
import json
import logging
import os

from app.planner_api import router as planner_router
from app.schema.financeAgent import FinancePreflightResult
from app.schema.plannerAgent import CrisisChangeAuditRecord
from app.schema.crisis_scenario import (
    CrisisBatchScenarioCreateRequest,
    CrisisBatchScenarioEnvelope,
    CrisisImpactRequest,
    CrisisScenarioCreateRequest,
    CrisisScenarioEnvelope,
)
from app.schema.pipeline_input import ContractUploadPackage
from app.service.approval import ApprovalExecutionError
from app.service.pipeline_service import submit_approval

app = FastAPI(title="MIS Talent — Agent Pipeline API")
app.include_router(planner_router)
logger = logging.getLogger("uvicorn.error")


def _pipeline_service():
    """Load agent dependencies only for endpoints that actually use them."""
    from app.service import pipeline_service

    return pipeline_service


def _finance_preflight_service():
    """Load the isolated Finance gate only for uploaded-contract requests."""
    from app.service import finance_preflight_service

    return finance_preflight_service


def _finance_completeness_service():
    """Load the read-only Finance gate for existing Team Pack contracts."""
    from app.service import finance_completeness_service

    return finance_completeness_service


def _contract_service():
    """Load contract persistence helpers without coupling list endpoints to them."""
    from app.service import contract_service

    return contract_service


def _scenario_approval_service():
    """Load scenario-scoped HITL continuation only for After approvals."""
    from app.service import scenario_approval

    return scenario_approval


def _data_catalog_service():
    """Load the read-only Supabase catalog helpers lazily."""
    from app.service import data_catalog_service

    return data_catalog_service


def _crisis_scenario_service():
    """Load graph/Crisis dependencies only for scenario endpoints."""
    from app.service import crisis_scenario_service

    return crisis_scenario_service


def _calculation_graph_service():
    """Load Neo4j dependencies only when a graph build is requested."""
    from app.service import calculation_graph_service

    return calculation_graph_service


async def _preflight_and_start(
    contract: ContractUploadPackage,
) -> FinancePreflightResult:
    return await _finance_preflight_service().preflight_and_start_pipeline(contract)

# Cho phép FE (React) gọi API + SSE từ origin khác. Dev: mặc định cho tất cả;
# production đặt CORS_ORIGINS="https://your-fe.com,https://..." trong .env.
_origins = os.getenv("CORS_ORIGINS", "*").strip()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _origins == "*" else [o.strip() for o in _origins.split(",")],
    allow_credentials=_origins != "*",
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/contracts")                                     # dashboard: hợp đồng đã xử lí (đầy đủ)
async def processed_contracts(limit: int = 100, offset: int = 0, latest_only: bool = True):
    return await _pipeline_service().list_processed_contracts(
        limit=limit,
        offset=offset,
        latest_only=latest_only,
    )


@app.get("/contracts/next-id")
async def next_contract_id():
    """Return a display-only preview; allocation happens atomically on submit."""
    contract_id = await asyncio.to_thread(
        _contract_service().get_next_contract_id_preview
    )
    return {"contract_id": contract_id}

@app.get("/contracts/overview")                            # JSON gọn: tên, giá trị, ngày, đề xuất
async def contract_overviews(limit: int = 100, offset: int = 0, latest_only: bool = True):
    return await _pipeline_service().list_contract_overviews(
        limit=limit,
        offset=offset,
        latest_only=latest_only,
    )

@app.get("/dashboard")
async def dashboard_data(limit: int = 100, offset: int = 0, latest_only: bool = True):
    """Bootstrap contracts, metrics and approvals with one browser request."""
    return await _pipeline_service().get_dashboard_data(
        limit=limit,
        offset=offset,
        latest_only=latest_only,
    )


@app.get("/data-catalog/tables")
async def data_catalog_tables():
    return await asyncio.to_thread(_data_catalog_service().list_catalog_tables)


@app.get("/data-catalog/contracts")
async def data_catalog_contracts():
    return await asyncio.to_thread(_data_catalog_service().list_contract_options)


@app.get("/data-catalog/tables/{table_name}")
async def data_catalog_table(table_name: str):
    try:
        return await asyncio.to_thread(
            _data_catalog_service().read_catalog_table,
            table_name,
        )
    except (KeyError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/contracts/validate")
async def validate_contract(contract: ContractUploadPackage):
    """Validate and echo a form payload without starting or persisting a run."""
    payload = contract.model_dump(mode="json")
    logger.info("Received contract form payload: contract_id=%s", contract.contract_id)
    return {
        "received": True,
        "message": "Contract payload received and validated",
        "contract": payload,
    }


@app.post("/finance/preflight", response_model=FinancePreflightResult)
async def finance_preflight(
    contract: ContractUploadPackage,
) -> FinancePreflightResult:
    """Check Finance readiness and start the full pipeline only when it is clean."""
    return await _preflight_and_start(contract)


@app.post("/runs")
async def create_run(contract: ContractUploadPackage | None = None):
    # Có body -> chạy 1 hợp đồng upload. Bỏ trống -> chạy CẢ LÔ hợp đồng có sẵn
    # trong database thật. Mọi chế độ đều đi qua Validator sau từng agent.
    if contract is not None:
        return await _preflight_and_start(contract)
    return await _pipeline_service().start_validated_pipeline_run(contract=None)

@app.post("/runs/validated")                               # chạy pipeline CÓ CỔNG QC
async def create_validated_run(
    contract: ContractUploadPackage | None = None,
    contract_id: str | None = None,
):
    # Finance ↔ Validate → Risk ↔ Validate → Decision ↔ Validate. Verdict không PASS
    # được log và gửi về agent trước để làm lại; chỉ dừng khi hết giới hạn attempt.
    if contract is not None and contract_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Choose either an uploaded contract body or contract_id",
        )
    if contract_id is not None:
        try:
            return await _finance_completeness_service().preflight_and_start_existing_contract(
                contract_id
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    payload = contract.model_dump(mode="json") if contract is not None else None
    return await _pipeline_service().start_validated_pipeline_run(
        contract=payload,
        existing_contract_id=contract_id,
    )

@app.get("/runs/{session_id}/events")                      # SSE cho dashboard
async def run_events(session_id: int):
    async def gen():
        async for ev in _pipeline_service().stream_run_events(session_id):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")

@app.get("/dashboard/events")
async def dashboard_events():
    """Notify the dashboard after a pipeline result is persisted."""
    async def gen():
        async for ev in _pipeline_service().stream_dashboard_events():
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")

@app.get("/runs/{session_id}")
async def run_result(session_id: int):
    return await _pipeline_service().get_run_result(session_id)

@app.get("/runs/{session_id}/decision")                    # Decision Card đầy đủ + reasons
async def run_decision(session_id: int):
    return await _pipeline_service().get_decision_cards(session_id)

@app.get("/runs/{session_id}/detail")
async def run_detail(session_id: int):
    return await _pipeline_service().get_run_detail(session_id)

@app.get("/runs/{session_id}/validations")                 # ValidationReport của validator
async def run_validations(session_id: int):
    return await _pipeline_service().get_validation_reports(session_id)


@app.post("/crisis/impact")
async def crisis_impact(request: CrisisImpactRequest):
    """Preview related graph nodes without applying or calculating a change."""
    try:
        return await asyncio.to_thread(
            _crisis_scenario_service().preview_crisis_impact,
            request,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/runs/{session_id}/calculation-graph")
async def build_calculation_graph(session_id: int):
    """Publish one graph per contract from a completed baseline context."""
    try:
        return await asyncio.to_thread(
            _calculation_graph_service().write_contract_calculation_graphs,
            session_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post(
    "/crisis/scenarios",
    response_model=CrisisScenarioEnvelope,
)
async def create_crisis_scenario(request: CrisisScenarioCreateRequest):
    """Apply one graph-resolved Finance change and persist a new scenario."""
    try:
        return await asyncio.to_thread(
            _crisis_scenario_service().create_crisis_scenario,
            request,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post(
    "/crisis/scenarios/batch",
    response_model=CrisisBatchScenarioEnvelope,
)
async def create_crisis_batch_scenario(
    request: CrisisBatchScenarioCreateRequest,
):
    """Apply one or more Finance changes as one atomic Crisis scenario."""
    try:
        return await asyncio.to_thread(
            _crisis_scenario_service().create_crisis_batch_scenario,
            request,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/crisis/scenarios/{scenario_id}")
async def crisis_scenario(scenario_id: str):
    try:
        return await asyncio.to_thread(
            _crisis_scenario_service().load_crisis_scenario,
            scenario_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _build_scenario_comparison(scenario_id: str) -> dict:
    """Baseline packs beside the scenario's FinanceChange/RiskChange/DecisionChange.

    The three change columns live on the baseline row, so "before" and "after"
    come from one session id. Missing columns are returned as null rather than
    as an error: a scenario whose downstream never completed is a real state the
    dashboard has to show, not a failed request.
    """

    from typing import Any

    from app.database.context_store import load_pipeline_context
    from app.database.crisis_scenario_store import (
        load_crisis_scenario,
        load_crisis_scenario_packs,
    )

    def _field_changes(payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Field-level before/after, read from the stored scenario itself.

        The Finance engine already records every applied change with its
        baseline and scenario value, so the diff is derivable from the context
        row. A separate audit table would only duplicate it and, when the
        migration has not been applied, leave the view empty for no reason.
        """

        finance_result = payload.get("finance_result")
        if not isinstance(finance_result, dict):
            finance_result = {}
        input_source = payload.get("input_source", "PLANNER_AGENT")

        # The applied result carries before/after; the request list carries how
        # it was asked for. Join them so the audit shows both.
        requested = {
            str(item.get("change_id")): item
            for item in payload.get("changes") or []
            if isinstance(item, dict)
        }

        rows: list[dict[str, Any]] = []
        for item in finance_result.get("changes") or []:
            if not isinstance(item, dict):
                continue
            ask = requested.get(str(item.get("change_id"))) or {}
            rows.append({
                "scenario_id": scenario_id,
                "crisis_field": ask.get("crisis_field") or item.get("target_kind"),
                "business_field": item.get("target_kind") or item.get("target_key"),
                "target_column": item.get("target_key"),
                "target_record_id": item.get("planner_change_id") or item.get("change_id"),
                "operation": ask.get("operation"),
                "unit": ask.get("unit"),
                "source_text": ask.get("source_text"),
                "requested_value": ask.get("value"),
                "before_value": item.get("baseline_before"),
                "after_value": item.get("scenario_after", item.get("change_after")),
                "input_source": input_source,
            })

        # finance_condition lines move Decision terms without touching a
        # calculator input, so they are recorded separately. One change can fan
        # out across several records, hence the per-record outcome rows.
        condition_meta = {
            str(item.get("change_id")): item
            for item in payload.get("condition_changes") or []
            if isinstance(item, dict)
        }
        for item in payload.get("condition_outcomes") or []:
            if not isinstance(item, dict):
                continue
            meta = condition_meta.get(str(item.get("change_id"))) or {}
            rows.append({
                "scenario_id": scenario_id,
                "crisis_field": item.get("target"),
                "business_field": item.get("target_field"),
                "target_column": item.get("target_field"),
                "target_table": item.get("target"),
                "target_record_id": item.get("record_id"),
                "operation": meta.get("operation"),
                "unit": meta.get("unit"),
                "source_text": meta.get("source_text"),
                "requested_value": meta.get("value"),
                "before_value": item.get("before_value"),
                "after_value": item.get("after_value"),
                "input_source": input_source,
            })
        scope_meta = {
            str(item.get("change_id")): item
            for item in payload.get("scope_changes") or []
            if isinstance(item, dict)
        }
        for item in payload.get("scope_outcomes") or []:
            if not isinstance(item, dict):
                continue
            meta = scope_meta.get(str(item.get("change_id"))) or {}
            rows.append({
                "scenario_id": scenario_id,
                "crisis_field": "scope_change",
                "business_field": item.get("target_metric"),
                "target_column": item.get("target_metric"),
                "target_table": "scope",
                "target_record_id": item.get("contract_id"),
                "operation": meta.get("operation"),
                "unit": meta.get("unit"),
                "source_text": meta.get("source_text"),
                "requested_value": meta.get("after_value"),
                "before_value": item.get("before_value"),
                "after_value": item.get("after_value"),
                "input_source": input_source,
            })
        return rows

    def _approval_spec(decision_pack: Any, finance_pack: Any) -> dict[str, Any] | None:
        """The exact bank precheck this state would need.

        ``build_precheck_approval_specs`` is a pure function of the Decision and
        Finance packs, so the scenario's requirement is derivable from the change
        columns with no extra plumbing. It matters because ``funding_need_type``
        selects the tool *and* its arguments: a Crisis Card that moves payment
        terms turns a performance-bond precheck into a trade-finance one, and
        approving the baseline would then fire the wrong bank call. Returns None
        when this state would not produce an actionable request at all.
        """
        from app.schema.decisionAgent import DecisionBatchOutput
        from app.schema.handoff_packs import FinanceBatchPack
        from app.service.credit_profile import load_contract_credit_profiles
        from app.service.precheck_approval import build_precheck_approval_specs

        if decision_pack is None or finance_pack is None:
            return None
        decisions = (
            decision_pack
            if isinstance(decision_pack, DecisionBatchOutput)
            else DecisionBatchOutput.model_validate(decision_pack)
        )
        finance = (
            finance_pack
            if isinstance(finance_pack, FinanceBatchPack)
            else FinanceBatchPack.model_validate(finance_pack)
        )
        decision = decisions.decisions[0] if decisions.decisions else None
        if decision is None:
            return None
        profiles = load_contract_credit_profiles(list(finance.contract_ids))
        specs = build_precheck_approval_specs(decisions, finance, profiles)
        spec = specs[0] if specs else None
        return {
            "tool": spec["tool"] if spec else None,
            "arguments": spec["arguments"] if spec else None,
            "funding_need_type": decision.funding_need_type,
            "bank_product_id": decision.selected_bank_product_id,
            "bank_product_name": decision.selected_bank_product_name,
            "capital_need": decision.capital_need,
        }

    def _read() -> dict[str, Any]:
        entry = load_crisis_scenario(scenario_id)
        baseline_session_id = int(entry["baseline_session_id"])
        after = load_crisis_scenario_packs(baseline_session_id, scenario_id)
        baseline = load_pipeline_context(baseline_session_id)

        def as_json(value: Any) -> Any:
            return value.model_dump(mode="json") if hasattr(value, "model_dump") else value

        before_approval = _approval_spec(baseline.decision_pack, baseline.finance_pack)
        after_approval = _approval_spec(
            after.get("decision_pack"),
            after.get("finance_pack"),
        )
        # A changed banking method is the case the founder must not miss: the
        # pending request on the baseline would call a tool the scenario has
        # already invalidated.
        method_changed = bool(
            before_approval
            and after_approval
            and (
                before_approval["tool"] != after_approval["tool"]
                or before_approval["funding_need_type"]
                != after_approval["funding_need_type"]
                or before_approval["bank_product_id"]
                != after_approval["bank_product_id"]
                or before_approval["arguments"] != after_approval["arguments"]
            )
        )

        return {
            "scenario_id": scenario_id,
            "approval_change": {
                "method_changed": method_changed,
                "before": before_approval,
                "after": after_approval,
            },
            "baseline_session_id": baseline_session_id,
            "status": after.get("status") or entry.get("status"),
            "downstream": after.get("downstream"),
            "changes": _field_changes(entry.get("result_payload") or {}),
            "before": {
                "finance_pack": as_json(baseline.finance_pack),
                "risk_pack": as_json(baseline.risk_pack),
                "decision_pack": as_json(baseline.decision_pack),
            },
            "after": {
                "finance_pack": after.get("finance_pack"),
                "risk_pack": after.get("risk_pack"),
                "decision_pack": after.get("decision_pack"),
            },
        }

    return _read()


@app.get("/crisis/scenarios/{scenario_id}/comparison")
async def crisis_scenario_comparison(scenario_id: str):
    """Comparison for one scenario id."""
    try:
        return await asyncio.to_thread(_build_scenario_comparison, scenario_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/runs/{session_id}/comparison")
async def run_comparison(session_id: int, contract_id: str | None = None):
    """Comparison for a pipeline session, without the caller naming a scenario.

    The dashboard knows which contract it is showing, not which Crisis scenario
    exists for it. Resolving here keeps a stale scenario id in a bookmarked URL
    from emptying the view, and matches one-scenario-per-contract.
    """

    from app.database.crisis_scenario_store import list_crisis_scenarios

    def _read_for_session() -> dict:
        scenarios = list_crisis_scenarios(session_id)
        if contract_id:
            wanted = str(contract_id)

            def covers(entry: dict) -> bool:
                pack = entry.get("finance_pack") or {}
                ids = pack.get("contract_ids")
                return isinstance(ids, list) and wanted in [str(x) for x in ids]

            scenarios = [item for item in scenarios if covers(item)]
        if not scenarios:
            raise LookupError(
                "No Crisis scenario for session "
                f"{session_id}{f' and contract {contract_id}' if contract_id else ''}"
            )
        # list_crisis_scenarios returns newest first.
        return _build_scenario_comparison(str(scenarios[0]["scenario_id"]))

    try:
        return await asyncio.to_thread(_read_for_session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get(
    "/crisis/scenarios/{scenario_id}/changes",
    response_model=list[CrisisChangeAuditRecord],
)
async def crisis_scenario_changes(scenario_id: str):
    from app.database.crisis_change_audit_store import list_change_audits

    try:
        rows = await asyncio.to_thread(list_change_audits, scenario_id)
        if not rows:
            raise LookupError(f"Crisis audit not found: {scenario_id}")
        return rows
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/runs/{session_id}/crisis-scenarios")
async def run_crisis_scenarios(session_id: int, limit: int = 100):
    try:
        return await asyncio.to_thread(
            _crisis_scenario_service().list_crisis_scenarios,
            session_id,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/runs/{session_id}/approvals")
async def approvals(session_id: int):
    return await _pipeline_service().list_pending_approvals(session_id)

@app.post("/runs/{session_id}/approvals/{approval_id}")    # founder duyệt
async def approve(session_id: int, approval_id: str, approved: bool):
    try:
        return await submit_approval(session_id, approval_id, approved)
    except ApprovalExecutionError as exc:
        status_code = (
            422 if exc.execution_error.startswith("ValueError:") else 502
        )
        raise HTTPException(
            status_code=status_code,
            detail={
                "code": "BANK_PRECHECK_EXECUTION_FAILED",
                "contract_id": exc.contract_id,
                "approval_id": exc.approval_id,
                "message": exc.execution_error,
            },
        ) from exc
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "APPROVAL_DECISION_REJECTED",
                "message": str(exc),
            },
        ) from exc


@app.get("/crisis/scenarios/{scenario_id}/approvals")
async def scenario_approvals(scenario_id: str):
    try:
        return await _scenario_approval_service().list_scenario_approvals(
            scenario_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/crisis/scenarios/{scenario_id}/approvals/{approval_id}")
async def approve_scenario(
    scenario_id: str,
    approval_id: str,
    approved: bool,
):
    try:
        return await _scenario_approval_service().submit_scenario_approval(
            scenario_id,
            approval_id,
            approved,
        )
    except ApprovalExecutionError as exc:
        status_code = (
            422 if exc.execution_error.startswith("ValueError:") else 502
        )
        raise HTTPException(
            status_code=status_code,
            detail={
                "code": "SCENARIO_BANK_PRECHECK_EXECUTION_FAILED",
                "contract_id": exc.contract_id,
                "approval_id": exc.approval_id,
                "message": exc.execution_error,
            },
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SCENARIO_APPROVAL_DECISION_REJECTED",
                "message": str(exc),
            },
        ) from exc
