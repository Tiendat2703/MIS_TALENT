"""Non-sensitive timing and token telemetry for Planner requests."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from app.Agent.plannerAgent import PlannerModelTelemetry
from app.schema.plannerAgent import PlannerChatResponse


@dataclass
class PlannerRequestMetrics:
    route: str
    service_tier: str
    catalog_ms: float = 0
    retrieval_ms: float = 0
    model_ms: float = 0
    persist_ms: float = 0
    total_ms: float = 0
    contracts_total: int = 0
    contracts_sent: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    request_id: str | None = None
    success: bool = False
    error_type: str | None = None

    def absorb_model_telemetry(
        self,
        telemetry: PlannerModelTelemetry,
    ) -> None:
        self.request_id = telemetry.request_id
        self.input_tokens = telemetry.input_tokens
        self.cached_input_tokens = telemetry.cached_input_tokens
        self.output_tokens = telemetry.output_tokens

    def as_log_data(self) -> dict[str, Any]:
        data = asdict(self)
        for key in (
            "catalog_ms",
            "retrieval_ms",
            "model_ms",
            "persist_ms",
            "total_ms",
        ):
            data[key] = round(float(data[key]), 2)
        return data

    def server_timing(self) -> str:
        return ", ".join(
            f"{name};dur={value:.2f}"
            for name, value in (
                ("catalog", self.catalog_ms),
                ("retrieval", self.retrieval_ms),
                ("model", self.model_ms),
                ("persist", self.persist_ms),
                ("total", self.total_ms),
            )
        )


@dataclass(frozen=True)
class PlannerChatExecution:
    response: PlannerChatResponse
    metrics: PlannerRequestMetrics


__all__ = ["PlannerChatExecution", "PlannerRequestMetrics"]

