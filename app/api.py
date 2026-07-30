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
from app.service.pipeline_service import (
    start_pipeline_run, stream_run_events, get_run_result,
    list_pending_approvals, submit_approval, list_processed_contracts,
    list_contract_overviews, get_decision_cards,
)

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
    """Parse the completed public.context baseline and publish it to Neo4j."""
    try:
        return await asyncio.to_thread(
            _calculation_graph_service().write_calculation_graph,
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
