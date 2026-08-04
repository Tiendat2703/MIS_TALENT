"""Deterministic evidence collector for the Validate Agent.

Orchestrator gửi cho validator hai thứ: (1) run_log của agent vừa chạy và (2) output
pack đã persist. Tool này gom đúng hai thứ đó theo ``session_id`` + ``stage`` và kèm
theo *policy* của stage (bảng/tool được phép, nguồn bị cấm, các bước quy trình bắt
buộc, loại output hợp lệ) để validator chỉ việc đối chiếu — nó KHÔNG tự phán xử ở
đây, việc phán xử là của LLM validator dựa trên checklist.
"""

from __future__ import annotations

from typing import Any

from agents import RunContextWrapper, function_tool

from app.Agent.bus import event_bus
from app.Agent.hooks import AppContext
from app.database.context_store import fetch_context_row
from app.schema.validatorAgent import STAGE_AGENT


# Khóa cột pack trong bảng public.context tương ứng mỗi stage.
STAGE_PACK_KEY = {
    "finance": "finance_pack",
    "risk": "risk_pack",
    "decision": "decision_pack",
}

# Policy từng stage — nguồn để validator đối chiếu ở nhóm B (tool/data source),
# C (output schema) và D (authority boundary). Đây KHÔNG phải verdict, chỉ là chuẩn.
STAGE_POLICY: dict[str, dict[str, Any]] = {
    "finance": {
        "allowed_input_tables": [
            "04_CONTRACTS", "06_ORDERS", "07_INVOICES", "08_BANK_TXN",
            "09_CASHFLOW", "02_OPC_PROFILE", "03_CUSTOMERS", "05_SERVICES",
            "05_PRODUCTS",
        ],
        "allowed_tools": [
            "load_and_validate", "reconcile_bank", "liquidity_funding",
            "classify_invoice", "margin_analysis", "missing_data",
            "prepare_finance_handoff",
        ],
        "forbidden_tools": [
            "list_bank_products", "precheck_performance_bond",
            "precheck_trade_finance", "precheck_micro_credit",
            "load_decision_context", "process_risk_context",
        ],
        "required_process_steps": [
            "data_validation", "invoice_bank_reconciliation", "liquidity_analysis",
            "ar_analysis", "margin_analysis", "funding_need_estimation",
            "finance_feature_pack_generation",
        ],
        # CON-005 bị đánh trượt oan ở phiên 148: hoá đơn duy nhất của nó còn ở
        # trạng thái Not issued nên mọi số thu và công nợ mở đều bằng 0, nhưng
        # validator đem các số 0 đó so với tổng quá hạn và tiền đã xác nhận của
        # danh mục rồi gọi là mâu thuẫn. Hai phạm vi này không so được với nhau.
        "scope_note": (
            "packs[] là phạm vi contract, portfolio_analysis là phạm vi danh mục. "
            "Số cấp hợp đồng chỉ được đối chiếu với hoá đơn và giao dịch CỦA CHÍNH "
            "hợp đồng đó, tuyệt đối không đối chiếu với tổng danh mục "
            "(overdue_total, confirmed_cash_total, not_issued_total) cho mọi vòng "
            "đời hợp đồng. Chênh lệch giữa hai phạm vi là bình thường, không phải "
            "mâu thuẫn. Khi mọi hoá đơn của hợp đồng còn Not issued thì paid, open "
            "receivable, overdue, confirmed collection và matched IDs bằng 0/rỗng "
            "là ĐÚNG, không phải thiếu dữ liệu và không được ra challenge ticket."
        ),
        "expected_output": "FinanceBatchPack / Finance Feature Pack (chỉ SỐ LIỆU)",
        "forbidden_output": [
            "Final Decision Card", "accept/reject cuối cùng",
            "partner service submission", "phán đoán rủi ro / readiness",
        ],
    },
    "risk": {
        "allowed_input_tables": [
            "13_RISK_RULES", "14_ALERTS", "08_BANK_TXN", "06_ORDERS",
            "20_DATA_CLASS", "FinanceBatchPack",
        ],
        "allowed_tools": ["process_risk_context"],
        "forbidden_tools": [
            "list_bank_products", "precheck_performance_bond",
            "precheck_trade_finance", "precheck_micro_credit",
            "load_decision_context",
        ],
        # Risk chạy TẤT ĐỊNH trong một tool (process_risk_context → build_risk_pack_impl),
        # nên run_log thường KHÔNG có process_step con. Đánh giá dựa trên NỘI DUNG
        # RiskBatchPack, không dựa vào process_steps_observed.
        "evaluation_note": (
            "QC ở đây là QC TOOL + SCHEMA + KHÔNG VƯỢT QUYỀN. Không phạt Risk vì "
            "không tìm ra rủi ro: rule_evaluations rỗng finding, status "
            "NOT_TRIGGERED / NOT_APPLICABLE / INSUFFICIENT_EVIDENCE, hay alerts "
            "rỗng đều là kết quả HỢP LỆ theo applicability. RR-005 là rule hoạt "
            "động: khi không có funding request thì phải là NOT_APPLICABLE, không "
            "được ép thành RULE_INACTIVE. run_log rỗng process_step cũng bình thường "
            "vì Risk chạy tất định trong một tool."
        ),
        "rule_status_policy": {
            "RR-005": (
                "ACTIVE rule. NOT_APPLICABLE when no contract-specific funding "
                "request exists; otherwise evaluate to TRIGGERED/NOT_TRIGGERED. "
                "RULE_INACTIVE is valid only when the database rule is inactive."
            ),
        },
        "expected_output": (
            "RiskBatchPack (all rule_evaluations including RR-005, assessment "
            "status, concluded risk level, review priority, alerts, split review flags)"
        ),
        "forbidden_output": [
            "Final Decision Card", "chọn sản phẩm ngân hàng cuối cùng",
            "accept/reject hợp đồng",
        ],
    },
    "decision": {
        "allowed_input_tables": [
            "FinanceBatchPack", "RiskBatchPack", "10_CREDIT_PROFILE",
            "11_BANK_PRODUCTS", "12_API_CATALOG",
        ],
        "allowed_tools": [
            "load_decision_context", "list_bank_products",
            "precheck_performance_bond", "precheck_trade_finance",
            "precheck_micro_credit",
        ],
        # Precheck API chỉ được gọi SAU human approval — validator phải chặn nếu
        # gọi trước (BLOCK_FINAL_DECISION). Không có tool bị cấm tuyệt đối ở đây.
        "forbidden_tools": ["process_risk_context", "prepare_finance_handoff"],
        "human_approval_gated_tools": [
            "precheck_performance_bond", "precheck_trade_finance",
            "precheck_micro_credit",
        ],
        "required_process_steps": [
            "load_decision_context", "decision_card_generation",
        ],
        "conditional_process_steps": {
            "bank_product_catalog_review": (
                "required when at least one case has a concrete authoritative "
                "funding need"
            ),
            "precheck_evaluation": (
                "required only for an actionable funding option with complete "
                "tool arguments; pending human approval is a valid outcome"
            ),
        },
        "expected_output": (
            "DecisionBatchOutput (Decision Card: option, đúng 3 reasons, "
            "human confirmation point, recommended partner service)"
        ),
        "forbidden_output": [
            "tự đặt external approval EXECUTED khi chưa có human approval",
            "tự gửi hồ sơ ngân hàng",
        ],
    },
}


def _get_snapshot(session_id: int) -> dict[str, Any]:
    snapshot = event_bus.get_snapshot(session_id)
    if snapshot is None:
        # Stage có thể đã chạy ở tiến trình khác; khôi phục từ file log.
        event_bus.restore_snapshot(session_id)
        snapshot = event_bus.get_snapshot(session_id)
    return snapshot or {"events": []}


def _stage_events(
    snapshot: dict[str, Any],
    agent_name: str,
    stage: str,
) -> list[dict[str, Any]]:
    """Return evidence for the latest attempt of one stage only.

    A failed attempt remains in the audit log, but must not contaminate the next
    validation pass after the challenged agent has rerun.
    """
    events = [
        event
        for event in snapshot.get("events", [])
        if event.get("agent") == agent_name or event.get("target_agent") == agent_name
    ]
    latest_attempt_index = next(
        (
            index
            for index in range(len(events) - 1, -1, -1)
            if events[index].get("type") == "stage_attempt_started"
            and (events[index].get("data") or {}).get("stage") == stage
        ),
        None,
    )
    if latest_attempt_index is not None:
        return events[latest_attempt_index:]
    return events


def _derive_run_log(
    events: list[dict[str, Any]],
    agent_name: str,
) -> dict[str, Any]:
    """Bóc tools_called / process_steps / handoffs / errors từ event thô."""
    tools_called: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    input_sources_used: list[str] = []
    process_steps: list[str] = []
    handoffs: list[dict[str, str]] = []
    errors: list[dict[str, Any]] = []
    attempt = 1
    validation_feedback: list[dict[str, Any]] = []
    for event in events:
        etype = event.get("type")
        if etype == "stage_attempt_started":
            data = event.get("data") or {}
            attempt = int(data.get("attempt") or attempt)
            feedback = data.get("validation_feedback")
            if isinstance(feedback, list):
                validation_feedback = feedback
        elif etype == "tool_started":
            name = event.get("tool_name")
            if name and name not in tools_called:
                tools_called.append(name)
            sources = event.get("data_sources") or []
            labels = [
                source.get("label")
                for source in sources
                if isinstance(source, dict) and source.get("label")
            ]
            for label in labels:
                if label not in input_sources_used:
                    input_sources_used.append(label)
            if name:
                tool_calls.append(
                    {
                        "tool_name": name,
                        "purpose": event.get("task") or "",
                        "data_sources": labels,
                    }
                )
        elif etype in {"finance_step", "data_supplemented", "data_request_required"}:
            task = event.get("task")
            if task:
                process_steps.append(task)
        elif etype == "agent_handoff":
            handoffs.append(
                {
                    "from": event.get("agent", ""),
                    "to": event.get("target_agent", ""),
                }
            )
        elif etype in {"run_error", "decision_update_rejected"}:
            errors.append(event.get("data") or {"message": event.get("task")})
    return {
        "run_id": events[0].get("run_id") if events else None,
        "agent_name": agent_name,
        "started_at": events[0].get("ts") if events else None,
        "completed_at": events[-1].get("ts") if events else None,
        "status": (
            "completed"
            if any(
                event.get("type") in {"stage_attempt_finished", "agent_finished"}
                for event in events
            )
            else "running"
        ),
        "input_sources_used": input_sources_used,
        "tools_called": tools_called,
        "tool_calls": tool_calls,
        "process_steps_observed": process_steps,
        "handoffs": handoffs,
        "errors": errors,
        "event_count": len(events),
        "attempt": attempt,
        "validation_feedback_received": validation_feedback,
    }


def collect_stage_evidence(session_id: int, stage: str) -> dict[str, Any]:
    """Gom run_log + output_pack + policy cho một stage. Không phán xử."""
    if stage not in STAGE_AGENT:
        raise ValueError(f"Unknown validation stage: {stage!r}")

    agent_name = STAGE_AGENT[stage]
    row = fetch_context_row(session_id)
    if row is None:
        raise LookupError(f"Pipeline context not found: session_id={session_id}")

    output_pack = row.get(STAGE_PACK_KEY[stage])
    snapshot = _get_snapshot(session_id)
    events = _stage_events(snapshot, agent_name, stage)

    return {
        "session_id": session_id,
        "stage": stage,
        "agent_under_review": agent_name,
        "policy": STAGE_POLICY[stage],
        "output_pack": output_pack,
        "output_pack_present": output_pack is not None,
        "run_log": _derive_run_log(events, agent_name),
        "raw_events": events,
        "run_status": snapshot.get("status"),
    }


@function_tool
async def load_validation_evidence(
    context: RunContextWrapper[AppContext],
    session_id: int,
    stage: str,
) -> dict:
    """Load run_log + output_pack + policy cho stage đang QC (finance/risk/decision).

    ``stage`` phải là một trong "finance", "risk", "decision". Tool chỉ đọc; validator
    tự đối chiếu với checklist rồi trả verdict. Số liệu trong pack là bất khả xâm phạm —
    validator không được sửa.
    """
    import asyncio

    if session_id != context.context.run_id:
        raise PermissionError(
            "Validation session_id does not match the Runner application context"
        )
    return await asyncio.to_thread(collect_stage_evidence, session_id, stage)


__all__ = [
    "STAGE_POLICY",
    "collect_stage_evidence",
    "load_validation_evidence",
]
