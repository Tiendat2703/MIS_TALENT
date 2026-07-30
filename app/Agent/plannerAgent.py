"""Single-call agent that extracts Crisis changes into a structured draft."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.Agent.prompt_loader import load_prompt
from app.schema.plannerAgent import (
    CrisisPlannerOutput,
    PlannerContractCandidate,
    RoutedPlannerOutput,
)

AGENT_NAME = "Crisis_Planner_Agent"
_PLANNER_AGENT: Any | None = None
logger = logging.getLogger(__name__)


class PlannerAgentExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class PlannerModelTelemetry:
    request_id: str | None = None
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class PlannerRunResult:
    output: RoutedPlannerOutput
    telemetry: PlannerModelTelemetry


@dataclass(frozen=True)
class PlannerRuntimeContext:
    contracts: list[PlannerContractCandidate]
    explicit_contract_ids: tuple[str, ...] = ()
    current_draft: CrisisPlannerOutput | None = None


def find_explicit_contract_ids(
    message: str,
    contracts: list[PlannerContractCandidate],
) -> tuple[str, ...]:
    return tuple(
        contract.contract_id
        for contract in contracts
        if re.search(
            rf"(?<![A-Za-z0-9_-]){re.escape(contract.contract_id)}"
            r"(?![A-Za-z0-9_-])",
            message,
            flags=re.IGNORECASE,
        )
    )


@lru_cache(maxsize=1)
def _base_prompt() -> str:
    return load_prompt("plannerAgent.md")


def get_planner_service_tier() -> str:
    tier = os.getenv("PLANNER_SERVICE_TIER", "default").strip().casefold()
    if tier not in {"default", "priority"}:
        raise RuntimeError(
            "PLANNER_SERVICE_TIER must be either 'default' or 'priority'"
        )
    return tier


def get_planner_max_output_tokens() -> int:
    try:
        value = int(os.getenv("PLANNER_MAX_OUTPUT_TOKENS", "450"))
    except ValueError as exc:
        raise RuntimeError("PLANNER_MAX_OUTPUT_TOKENS must be an integer") from exc
    if not 200 <= value <= 1_000:
        raise RuntimeError(
            "PLANNER_MAX_OUTPUT_TOKENS must be between 200 and 1000"
        )
    return value


@lru_cache(maxsize=8)
def _prompt_cache_key(model: str) -> str:
    schema = json.dumps(
        RoutedPlannerOutput.model_json_schema(),
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(
        f"{model}\n{_base_prompt()}\n{schema}".encode()
    ).hexdigest()[:32]
    return f"crisis-planner:{digest}"


def _instructions(run_context: Any, _agent: Any) -> str:
    context: PlannerRuntimeContext = run_context.context
    backend_context = {
        "mode": "FOLLOW_UP" if context.current_draft else "BOOTSTRAP",
        "candidates": [
            contract.model_dump(mode="json")
            for contract in context.contracts
        ],
        "explicit_contract_ids": list(context.explicit_contract_ids),
        "draft": (
            context.current_draft.model_dump(mode="json")
            if context.current_draft
            else None
        ),
    }
    return (
        f"{_base_prompt()}\n\n"
        "BACKEND_CONTEXT (read-only):\n"
        f"{json.dumps(backend_context, ensure_ascii=False, separators=(',', ':'))}"
    )


def build_planner_agent():
    from agents import Agent, ModelSettings, OpenAIChatCompletionsModel

    from app.Agent.config import OPENAI_MODEL, get_openai_client

    return Agent(
        name=AGENT_NAME,
        model=OpenAIChatCompletionsModel(
            model=OPENAI_MODEL,
            openai_client=get_openai_client(),
        ),
        instructions=_instructions,
        output_type=RoutedPlannerOutput,
        tools=[],
        handoffs=[],
        model_settings=ModelSettings(
            temperature=0,
            max_tokens=get_planner_max_output_tokens(),
            extra_args={
                "service_tier": get_planner_service_tier(),
                "prompt_cache_key": _prompt_cache_key(OPENAI_MODEL),
            },
        ),
    )


def get_planner_agent():
    global _PLANNER_AGENT
    if _PLANNER_AGENT is None:
        _PLANNER_AGENT = build_planner_agent()
    return _PLANNER_AGENT


def _to_run_result(result: Any) -> PlannerRunResult:
    output = (
        result.final_output
        if isinstance(result.final_output, RoutedPlannerOutput)
        else RoutedPlannerOutput.model_validate(result.final_output)
    )
    responses = list(getattr(result, "raw_responses", ()) or ())
    input_tokens = cached_tokens = output_tokens = 0
    for response in responses:
        usage = getattr(response, "usage", None)
        if usage is None:
            continue
        input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        details = getattr(usage, "input_tokens_details", None)
        cached_tokens += int(getattr(details, "cached_tokens", 0) or 0)

    return PlannerRunResult(
        output=output,
        telemetry=PlannerModelTelemetry(
            request_id=(
                getattr(responses[-1], "request_id", None)
                if responses
                else None
            ),
            input_tokens=input_tokens,
            cached_input_tokens=cached_tokens,
            output_tokens=output_tokens,
        ),
    )


async def _run(
    message: str,
    *,
    context: PlannerRuntimeContext,
    session: Any = None,
    error_message: str,
) -> PlannerRunResult:
    from agents import Runner

    try:
        kwargs = {"context": context, "max_turns": 1}
        if session is not None:
            kwargs["session"] = session
        result = await Runner.run(get_planner_agent(), message, **kwargs)
        return _to_run_result(result)
    except Exception as exc:
        body = getattr(exc, "body", None)
        logger.error(
            "[PLANNER] model call failed error=%s param=%s",
            type(exc).__name__,
            body.get("param") if isinstance(body, dict) else None,
        )
        raise PlannerAgentExecutionError(error_message) from exc


async def run_planner_bootstrap(
    message: str,
    *,
    draft_id: str,
    contracts: list[PlannerContractCandidate],
) -> PlannerRunResult:
    del draft_id
    return await _run(
        message,
        context=PlannerRuntimeContext(
            contracts=contracts,
            explicit_contract_ids=find_explicit_contract_ids(
                message,
                contracts,
            ),
        ),
        error_message=(
            "Planner không thể nhận diện hợp đồng từ nội dung ở lượt này."
        ),
    )


async def run_planner_agent(
    message: str,
    *,
    current_draft: CrisisPlannerOutput,
    session: Any,
) -> PlannerRunResult:
    return await _run(
        message,
        context=PlannerRuntimeContext(
            contracts=[],
            current_draft=current_draft,
        ),
        session=session,
        error_message="Planner không thể chuẩn hóa nội dung ở lượt này.",
    )


__all__ = [
    "AGENT_NAME",
    "PlannerAgentExecutionError",
    "PlannerModelTelemetry",
    "PlannerRunResult",
    "PlannerRuntimeContext",
    "build_planner_agent",
    "find_explicit_contract_ids",
    "get_planner_agent",
    "get_planner_max_output_tokens",
    "get_planner_service_tier",
    "run_planner_agent",
    "run_planner_bootstrap",
]
