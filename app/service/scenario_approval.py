"""Human-gated bank approval for persisted Crisis scenario outputs."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from app.Agent.hooks import AppContext
from app.Agent.state_store import (
    get_approval_state,
    read_approval_state_snapshot,
    restore_approval_state,
    scenario_approval_scope,
)
from app.database.context_store import (
    activate_staged_pipeline_context,
    discard_staged_pipeline_context,
    stage_complete_pipeline_context,
)
from app.database.crisis_scenario_store import (
    load_crisis_scenario,
    load_crisis_scenario_packs,
    update_crisis_decision_after_approval,
)
from app.schema.decisionAgent import DecisionBatchOutput
from app.schema.handoff_packs import FinanceBatchPack, RiskBatchPack
from app.service.approval import decide_approval, get_pending_approvals
from app.service.credit_profile import load_contract_credit_profiles
from app.service.precheck_approval import ensure_precheck_approval_requests
from app.service.scenario_overrides import activate_scenario_overrides


_SCENARIO_APPROVAL_LOCKS: defaultdict[int, asyncio.Lock] = defaultdict(
    asyncio.Lock
)


def _scenario_packages(
    scenario_id: str,
) -> tuple[
    int,
    FinanceBatchPack,
    RiskBatchPack,
    DecisionBatchOutput,
    dict[str, Any] | None,
]:
    entry = load_crisis_scenario(scenario_id)
    run_id = int(entry["baseline_session_id"])
    packs = load_crisis_scenario_packs(run_id, scenario_id)
    downstream = packs.get("downstream")
    if not isinstance(downstream, dict) or downstream.get("status") != "COMPLETE":
        raise ValueError(
            f"Scenario approval is not ready: {scenario_id}"
        )
    if not all(packs.get(key) is not None for key in (
        "finance_pack",
        "risk_pack",
        "decision_pack",
    )):
        raise LookupError(f"Scenario is missing complete packs: {scenario_id}")
    return (
        run_id,
        FinanceBatchPack.model_validate(packs["finance_pack"]),
        RiskBatchPack.model_validate(packs["risk_pack"]),
        DecisionBatchOutput.model_validate(packs["decision_pack"]),
        packs.get("approval_state")
        if isinstance(packs.get("approval_state"), dict)
        else None,
    )


def _recovery_snapshot(
    *,
    run_id: int,
    scenario_id: str,
    finance: FinanceBatchPack,
    decision: DecisionBatchOutput,
) -> dict[str, Any]:
    contract_ids = list(finance.contract_ids)
    source_data = dict(finance.baseline_inputs)
    original_input = json.dumps(
        {
            "session_id": run_id,
            "scenario_id": scenario_id,
            "mode": "CRISIS_SCENARIO_APPROVAL_RECOVERY",
            "contract_ids": contract_ids,
        },
        ensure_ascii=False,
    )
    context = AppContext(
        document_id=f"SCENARIO-{run_id}",
        original_input=original_input,
        run_id=run_id,
        contract_id=contract_ids[0] if len(contract_ids) == 1 else None,
        contract_ids=contract_ids,
        scenario=scenario_id,
        finance_store={"data": source_data},
    )
    now = datetime.now(timezone.utc).isoformat()
    return {
        "version": 2,
        "revision": 0,
        "run_id": run_id,
        "created_at": now,
        "updated_at": now,
        "workflow_status": "review",
        "context": asdict(context),
        "user_input": original_input,
        "metadata": {
            "mode": "CRISIS_SCENARIO",
            "scenario_id": scenario_id,
            "contract_ids": contract_ids,
            "recovered": True,
        },
        "approval_requests": [],
        "decision_result": decision.model_dump(mode="json"),
        "conversation_items": [],
    }


async def _ensure_scenario_state(
    *,
    run_id: int,
    scenario_id: str,
    finance: FinanceBatchPack,
    decision: DecisionBatchOutput,
    persisted_state: dict[str, Any] | None,
) -> dict[str, Any]:
    try:
        await get_approval_state(run_id)
    except FileNotFoundError:
        await restore_approval_state(
            run_id,
            persisted_state or _recovery_snapshot(
                run_id=run_id,
                scenario_id=scenario_id,
                finance=finance,
                decision=decision,
            ),
        )

    profiles = await asyncio.to_thread(
        load_contract_credit_profiles,
        finance.contract_ids,
    )
    await ensure_precheck_approval_requests(
        run_id,
        decision,
        finance,
        profiles,
    )
    return await get_approval_state(run_id)


def _persist_scenario_state(
    *,
    run_id: int,
    scenario_id: str,
    decision: DecisionBatchOutput,
    state: dict[str, Any],
) -> None:
    update_crisis_decision_after_approval(
        scenario_id=scenario_id,
        baseline_session_id=run_id,
        decision_pack=decision,
        approval_state=state,
    )


async def list_scenario_approvals(scenario_id: str) -> list[dict[str, Any]]:
    entry = await asyncio.to_thread(load_crisis_scenario, scenario_id)
    scoped_run_id = int(entry["baseline_session_id"])
    async with _SCENARIO_APPROVAL_LOCKS[scoped_run_id]:
        run_id, finance, risk, decision, persisted_state = await asyncio.to_thread(
            _scenario_packages,
            scenario_id,
        )
        discard_staged_pipeline_context(run_id)
        stage_complete_pipeline_context(run_id, finance, risk, decision)
        try:
            with ExitStack() as stack:
                stack.enter_context(scenario_approval_scope(scenario_id))
                stack.enter_context(activate_staged_pipeline_context(run_id))
                source = finance.baseline_inputs
                stack.enter_context(activate_scenario_overrides(
                    bank_products=source.get("bank_products"),
                    orders=source.get("orders"),
                    contracts=source.get("contracts"),
                ))
                state = await _ensure_scenario_state(
                    run_id=run_id,
                    scenario_id=scenario_id,
                    finance=finance,
                    decision=decision,
                    persisted_state=persisted_state,
                )
                requests = await get_pending_approvals(run_id)
                state = read_approval_state_snapshot(run_id)
            await asyncio.to_thread(
                _persist_scenario_state,
                run_id=run_id,
                scenario_id=scenario_id,
                decision=decision,
                state=state,
            )
            return requests
        finally:
            discard_staged_pipeline_context(run_id)


async def submit_scenario_approval(
    scenario_id: str,
    approval_id: str,
    approved: bool,
) -> dict[str, Any]:
    entry = await asyncio.to_thread(load_crisis_scenario, scenario_id)
    run_id = int(entry["baseline_session_id"])
    async with _SCENARIO_APPROVAL_LOCKS[run_id]:
        run_id, finance, risk, decision, persisted_state = await asyncio.to_thread(
            _scenario_packages,
            scenario_id,
        )
        discard_staged_pipeline_context(run_id)
        stage_complete_pipeline_context(run_id, finance, risk, decision)
        updated = decision
        state: dict[str, Any] | None = None
        try:
            with ExitStack() as stack:
                stack.enter_context(scenario_approval_scope(scenario_id))
                stack.enter_context(activate_staged_pipeline_context(run_id))
                source = finance.baseline_inputs
                stack.enter_context(activate_scenario_overrides(
                    bank_products=source.get("bank_products"),
                    orders=source.get("orders"),
                    contracts=source.get("contracts"),
                ))
                await _ensure_scenario_state(
                    run_id=run_id,
                    scenario_id=scenario_id,
                    finance=finance,
                    decision=decision,
                    persisted_state=persisted_state,
                )
                result = await decide_approval(
                    run_id,
                    approval_id,
                    approved,
                )
                updated = DecisionBatchOutput.model_validate(result)
                state = read_approval_state_snapshot(run_id)
                pending = await get_pending_approvals(run_id)
        finally:
            try:
                if state is None:
                    try:
                        with scenario_approval_scope(scenario_id):
                            state = read_approval_state_snapshot(run_id)
                    except FileNotFoundError:
                        state = None
                if state is not None:
                    await asyncio.to_thread(
                        _persist_scenario_state,
                        run_id=run_id,
                        scenario_id=scenario_id,
                        decision=updated,
                        state=state,
                    )
            finally:
                discard_staged_pipeline_context(run_id)

        assert state is not None
        return {
            "scenario_id": scenario_id,
            "session_id": run_id,
            "approval_id": approval_id,
            "approved": approved,
            "status": state.get("workflow_status", "review"),
            "decision_result": updated.model_dump(mode="json"),
            "pending_approvals": pending,
        }


__all__ = ["list_scenario_approvals", "submit_scenario_approval"]
