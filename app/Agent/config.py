"""AI Core Configuration — single source of truth for keys & env vars."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI
from openai.types.shared.reasoning import Reasoning

_APP_DIR = Path(__file__).resolve().parents[1]
_WORKSPACE_DIR = _APP_DIR.parent

# Resolve configuration independently of the process working directory.  Shell
# variables keep precedence; app/.env is the project-local fallback.
load_dotenv(_APP_DIR / ".env", override=False)
load_dotenv(_WORKSPACE_DIR / ".env", override=False)

AGENT_DOCUMENT_TEXT_LIMIT = int(os.getenv("AGENT_DOCUMENT_TEXT_LIMIT", "12000"))

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.5")
OPENAI_TEMPERATURE = float(os.getenv("OPENAI_TEMPERATURE", "0.7"))
OPENAI_MAX_TOKENS = int(os.getenv("OPENAI_MAX_TOKENS", "2048"))
OPENAI_CLIENT = AsyncOpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None


def pipeline_skip_validator() -> bool:
    """Return whether Finance/Risk/Decision should bypass Validator gates."""

    raw = os.getenv("PIPELINE_SKIP_VALIDATOR", "false").strip().casefold()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off", ""}:
        return False
    raise RuntimeError(
        "PIPELINE_SKIP_VALIDATOR must be true/false, 1/0, yes/no, or on/off"
    )


def get_openai_client() -> AsyncOpenAI:
    if OPENAI_CLIENT is None:
        raise RuntimeError(
            "Missing OPENAI_API_KEY. Set it in the shell, app/.env, or .env."
        )
    return OPENAI_CLIENT


def chat_completions_tool_reasoning() -> Reasoning:
    """Disable reasoning for Chat Completions calls that expose function tools.

    Some GPT-5 variants default to a non-zero reasoning effort server-side.
    Chat Completions rejects that combination when function tools are present,
    so tool-using agents must send ``reasoning_effort=none`` explicitly.
    """

    return Reasoning(effort="none")


__all__ = [
    "AGENT_DOCUMENT_TEXT_LIMIT",
    "OPENAI_API_KEY",
    "OPENAI_CLIENT",
    "OPENAI_MAX_TOKENS",
    "OPENAI_MODEL",
    "OPENAI_TEMPERATURE",
    "chat_completions_tool_reasoning",
    "get_openai_client",
    "pipeline_skip_validator",
]
