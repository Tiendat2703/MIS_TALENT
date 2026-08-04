"""Write the before/after analysis shown under the two Decision Cards.

Two halves, and only the second one uses a model:

* the dossier is computed from the stored packs, so the evidence is the same
  every time it is asked for;
* the prose is written over that dossier, so the wording is the model's but every
  figure in it came from the run.

The panel must never be the reason a dashboard is blank. A model failure returns
the dossier alone, and the caller renders it as a table.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.schema.scenario_analysis import (
    ScenarioAnalysis,
    ScenarioAnalysisEnvelope,
    ScenarioChangeDossier,
)
from app.service.scenario_dossier import build_change_dossier

AGENT_NAME = "Scenario_Analyst"

# One analysis per scenario. The dossier is derived from immutable stored packs,
# so a second request for the same scenario would spend a model call to produce
# the same reading. Cleared with the process, which is the right lifetime: a
# restart is also when a code change could alter the dossier.
_CACHE: dict[str, ScenarioAnalysisEnvelope] = {}


def _build_analyst_agent():
    from agents import Agent, ModelSettings, OpenAIChatCompletionsModel

    from app.Agent.config import (
        OPENAI_MODEL,
        chat_completions_tool_reasoning,
        get_openai_client,
    )
    from app.Agent.prompt_loader import load_prompt

    return Agent(
        name=AGENT_NAME,
        model=OpenAIChatCompletionsModel(
            model=OPENAI_MODEL,
            openai_client=get_openai_client(),
        ),
        instructions=load_prompt("scenarioAnalyst.md"),
        tools=[],
        output_type=ScenarioAnalysis,
        # No tools here, and the API rejects parallel_tool_calls without them.
        model_settings=ModelSettings(
            reasoning=chat_completions_tool_reasoning(),
        ),
    )


_AGENT = None


def _agent():
    global _AGENT
    if _AGENT is None:
        _AGENT = _build_analyst_agent()
    return _AGENT


def _causal_chain(
    baseline_session_id: int,
    contract_id: str | None,
    dossier_keys: list[str],
) -> list[str]:
    """Ask the calculation graph what the announced change reaches.

    Without this the model can list what moved but not say what caused what. A
    graph that cannot be built is not worth failing the panel over: the dossier
    still names the changes and the figures.
    """
    if not contract_id or not dossier_keys:
        return []
    try:
        from app.database.context_store import load_pipeline_context
        from app.service.calculation_graph_service import (
            get_impacted_nodes_from_pack,
            parse_calculation_graph_from_context,
        )

        pack = parse_calculation_graph_from_context(
            load_pipeline_context(baseline_session_id),
            contract_id=contract_id,
        )
        seen: dict[str, int] = {}
        for key in dossier_keys:
            impact = get_impacted_nodes_from_pack(
                pack,
                changed_key=key,
                scope_id=contract_id,
            )
            for node in impact.get("impacted_nodes") or []:
                canonical = str(node.get("canonical_key"))
                depth = int(node.get("depth") or 0)
                if canonical not in seen or depth < seen[canonical]:
                    seen[canonical] = depth
        return [
            canonical
            for canonical, _ in sorted(seen.items(), key=lambda item: (item[1], item[0]))
        ]
    except Exception as exc:  # noqa: BLE001 - a missing graph is not a failure
        print(f"[analysis] no causal chain for {contract_id}: {type(exc).__name__}: {exc}")
        return []


def _prompt_payload(dossier: ScenarioChangeDossier) -> str:
    return json.dumps(dossier.model_dump(mode="json"), ensure_ascii=False, indent=2)


async def build_scenario_analysis(
    comparison: dict[str, Any],
    *,
    contract_id: str | None = None,
    refresh: bool = False,
) -> ScenarioAnalysisEnvelope:
    """Return the analysis for one scenario, writing it once and reusing it."""

    scenario_id = str(comparison.get("scenario_id") or "")
    cache_key = f"{scenario_id}:{contract_id or ''}"
    if not refresh and cache_key in _CACHE:
        return _CACHE[cache_key]

    baseline_session_id = int(comparison.get("baseline_session_id") or 0)
    dossier = build_change_dossier(comparison, contract_id=contract_id)
    dossier = dossier.model_copy(
        update={
            "causal_chain": _causal_chain(
                baseline_session_id,
                dossier.contract_id,
                [
                    item.target_column
                    for item in dossier.announced_changes
                    if item.target_column
                ],
            )
        }
    )

    generated_at = datetime.now(UTC).isoformat()
    if dossier.is_empty:
        # Nothing differs at all: say so plainly rather than asking a model to
        # find meaning that is not in the data.
        envelope = ScenarioAnalysisEnvelope(
            scenario_id=scenario_id,
            generated_at=generated_at,
            source="DOSSIER_ONLY",
            dossier=dossier,
            note=(
                "Kịch bản này không làm thay đổi chỉ số hay quyết định nào so với "
                "baseline."
            ),
        )
        _CACHE[cache_key] = envelope
        return envelope

    try:
        from agents import Runner

        result = await Runner.run(
            _agent(),
            input=_prompt_payload(dossier),
            max_turns=2,
        )
        analysis = result.final_output
        if not isinstance(analysis, ScenarioAnalysis):
            raise TypeError("Scenario analyst did not return a ScenarioAnalysis")
        envelope = ScenarioAnalysisEnvelope(
            scenario_id=scenario_id,
            generated_at=generated_at,
            source="MODEL",
            dossier=dossier,
            analysis=analysis,
        )
    except Exception as exc:  # noqa: BLE001 - the evidence is still worth showing
        print(f"[analysis] model write failed: {type(exc).__name__}: {exc}")
        envelope = ScenarioAnalysisEnvelope(
            scenario_id=scenario_id,
            generated_at=generated_at,
            source="DOSSIER_ONLY",
            dossier=dossier,
            note=(
                "Chưa tạo được phần diễn giải; bảng dưới đây là dữ liệu thay đổi "
                "đã đối chiếu từ hai lần chạy."
            ),
        )

    _CACHE[cache_key] = envelope
    return envelope


def clear_analysis_cache() -> None:
    _CACHE.clear()


__all__ = ["build_scenario_analysis", "clear_analysis_cache"]
