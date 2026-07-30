"""Sequential warm-latency benchmark for the Crisis Planner HTTP API.

Run the backend once per service tier, then execute this script with the same
arguments. Contract hints are read from the live catalog instead of being
embedded in the benchmark.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import dataclass
from itertools import cycle, islice
from pathlib import Path
from time import perf_counter
from typing import Any

import requests

_WORKSPACE_DIR = Path(__file__).resolve().parents[1]
if str(_WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(_WORKSPACE_DIR))

from app.database.repository import close_db_pool
from app.schema.plannerAgent import PlannerContractCandidate
from app.service.planner_service import get_cached_planner_contract_candidates


@dataclass(frozen=True)
class BenchmarkCase:
    name: str
    message: str
    expected_intent: str
    expected_contract_id: str | None = None
    expects_draft: bool = False


@dataclass(frozen=True)
class Sample:
    group: str
    case: str
    client_ms: float
    server_ms: dict[str, float]


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


def _parse_server_timing(value: str | None) -> dict[str, float]:
    timings: dict[str, float] = {}
    for entry in (value or "").split(","):
        parts = [part.strip() for part in entry.split(";")]
        if not parts or not parts[0]:
            continue
        duration = next(
            (
                part.removeprefix("dur=")
                for part in parts[1:]
                if part.startswith("dur=")
            ),
            None,
        )
        if duration is not None:
            timings[parts[0]] = float(duration)
    return timings


def _select_contract(
    contract_id: str | None,
) -> PlannerContractCandidate:
    contracts = get_cached_planner_contract_candidates()
    if not contracts:
        raise RuntimeError("Contract catalog is empty")
    if contract_id is not None:
        for contract in contracts:
            if contract.contract_id.casefold() == contract_id.casefold():
                return contract
        raise RuntimeError(f"Contract {contract_id!r} is not in the catalog")
    return next(
        (
            contract
            for contract in contracts
            if contract.customer_name and contract.description
        ),
        contracts[0],
    )


def _general_cases() -> list[BenchmarkCase]:
    return [
        BenchmarkCase("hello", "Hello", "GENERAL"),
        BenchmarkCase("greeting", "Xin chào Planner", "GENERAL"),
        BenchmarkCase(
            "capability",
            "Bạn có thể hỗ trợ tôi những gì?",
            "GENERAL",
        ),
    ]


def _contract_cases(
    contract: PlannerContractCandidate,
) -> list[BenchmarkCase]:
    cases = [
        BenchmarkCase(
            "exact-cost",
            f"Hợp đồng {contract.contract_id} có chi phí tăng 15%.",
            "CONTRACT",
            contract.contract_id,
            True,
        ),
        BenchmarkCase(
            "exact-two-changes",
            (
                f"Hợp đồng {contract.contract_id} chậm 10 ngày và "
                "chi phí các đơn hàng còn lại tăng 15%."
            ),
            "CONTRACT",
            contract.contract_id,
            True,
        ),
        BenchmarkCase(
            "missing-contract",
            "Chi phí các đơn hàng còn lại tăng 15%.",
            "CONTRACT",
        ),
    ]
    if contract.customer_name:
        cases.append(
            BenchmarkCase(
                "customer",
                (
                    f"Hợp đồng của {contract.customer_name} có chi phí "
                    "các đơn hàng còn lại tăng 15%."
                ),
                "CONTRACT",
                contract.contract_id,
                True,
            )
        )
    if contract.description:
        cases.append(
            BenchmarkCase(
                "description",
                (
                    f"{contract.description}. Các đơn hàng còn lại "
                    "dự kiến chậm 10 ngày."
                ),
                "CONTRACT",
                contract.contract_id,
                True,
            )
        )
    return cases


class PlannerBenchmark:
    def __init__(self, base_url: str, timeout_seconds: float):
        self._chat_url = f"{base_url.rstrip('/')}/planner/chat"
        self._draft_url = f"{base_url.rstrip('/')}/planner/drafts"
        self._session = requests.Session()
        self._timeout_seconds = timeout_seconds
        self.errors: list[str] = []

    def _post_chat(
        self,
        case: BenchmarkCase,
        *,
        group: str,
        draft_id: str | None = None,
    ) -> tuple[Sample | None, dict[str, Any] | None]:
        started = perf_counter()
        try:
            response = self._session.post(
                self._chat_url,
                json={"message": case.message, "draft_id": draft_id},
                timeout=self._timeout_seconds,
            )
        except requests.RequestException as exc:
            self.errors.append(f"{group}/{case.name}: {type(exc).__name__}")
            return None, None
        client_ms = (perf_counter() - started) * 1_000
        if not response.ok:
            self.errors.append(
                f"{group}/{case.name}: HTTP {response.status_code}"
            )
            return None, None

        payload = response.json()
        draft = payload.get("draft")
        actual_contract = draft.get("contract_id") if draft else None
        if payload.get("intent") != case.expected_intent:
            self.errors.append(f"{group}/{case.name}: wrong intent")
        if (
            case.expected_contract_id is not None
            and actual_contract != case.expected_contract_id
        ):
            self.errors.append(f"{group}/{case.name}: wrong contract")
        if case.expects_draft and draft is None:
            self.errors.append(f"{group}/{case.name}: missing draft")

        return (
            Sample(
                group=group,
                case=case.name,
                client_ms=client_ms,
                server_ms=_parse_server_timing(
                    response.headers.get("Server-Timing")
                ),
            ),
            payload,
        )

    def _reset(self, draft_id: str | None) -> None:
        if not draft_id:
            return
        url = f"{self._draft_url}/{requests.utils.quote(draft_id)}/reset"
        try:
            response = self._session.post(
                url,
                timeout=self._timeout_seconds,
            )
            if not response.ok:
                self.errors.append(
                    f"cleanup/{draft_id}: HTTP {response.status_code}"
                )
        except requests.RequestException as exc:
            self.errors.append(
                f"cleanup/{draft_id}: {type(exc).__name__}"
            )

    def run_case(
        self,
        case: BenchmarkCase,
        *,
        group: str,
    ) -> Sample | None:
        sample, payload = self._post_chat(case, group=group)
        draft = payload.get("draft") if payload else None
        self._reset(draft.get("draft_id") if draft else None)
        return sample

    def run_follow_up(
        self,
        contract: PlannerContractCandidate,
    ) -> Sample | None:
        bootstrap = BenchmarkCase(
            "follow-up-bootstrap",
            f"Hợp đồng {contract.contract_id} có chi phí tăng 15%.",
            "CONTRACT",
            contract.contract_id,
            True,
        )
        _sample, payload = self._post_chat(bootstrap, group="setup")
        draft = payload.get("draft") if payload else None
        if not draft:
            return None

        follow_up = BenchmarkCase(
            "follow-up",
            "Bổ sung: các đơn hàng còn lại chậm 10 ngày.",
            "CONTRACT",
            contract.contract_id,
            True,
        )
        sample, _payload = self._post_chat(
            follow_up,
            group="follow_up",
            draft_id=draft["draft_id"],
        )
        self._reset(draft["draft_id"])
        return sample


def _summary(samples: list[Sample]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for group in ("general", "contract", "follow_up"):
        group_samples = [sample for sample in samples if sample.group == group]
        client_values = [sample.client_ms for sample in group_samples]
        components = {
            component: [
                sample.server_ms[component]
                for sample in group_samples
                if component in sample.server_ms
            ]
            for component in (
                "catalog",
                "retrieval",
                "model",
                "persist",
                "total",
            )
        }
        result[group] = {
            "count": len(group_samples),
            "client_p50_ms": round(_percentile(client_values, 0.50), 2),
            "client_p95_ms": round(_percentile(client_values, 0.95), 2),
            "server_p95_ms": {
                name: round(_percentile(values, 0.95), 2)
                for name, values in components.items()
                if values
            },
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--contract-id")
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--general-runs", type=int, default=30)
    parser.add_argument("--contract-runs", type=int, default=30)
    parser.add_argument("--follow-up-runs", type=int, default=20)
    parser.add_argument("--timeout-seconds", type=float, default=15)
    parser.add_argument("--target-ms", type=float, default=3_000)
    parser.add_argument(
        "--tier-label",
        default=os.getenv("PLANNER_SERVICE_TIER", "default"),
    )
    args = parser.parse_args()

    benchmark = PlannerBenchmark(args.base_url, args.timeout_seconds)
    samples: list[Sample] = []
    try:
        contract = _select_contract(args.contract_id)
        warmup_case = _general_cases()[0]
        for _ in range(args.warmup):
            benchmark.run_case(warmup_case, group="warmup")

        for case in islice(cycle(_general_cases()), args.general_runs):
            sample = benchmark.run_case(case, group="general")
            if sample is not None:
                samples.append(sample)

        for case in islice(
            cycle(_contract_cases(contract)),
            args.contract_runs,
        ):
            sample = benchmark.run_case(case, group="contract")
            if sample is not None:
                samples.append(sample)

        for _ in range(args.follow_up_runs):
            sample = benchmark.run_follow_up(contract)
            if sample is not None:
                samples.append(sample)
    finally:
        close_db_pool()

    summary = {
        "tier": args.tier_label,
        "target_ms": args.target_ms,
        "contract_id": contract.contract_id,
        "groups": _summary(samples),
        "errors": benchmark.errors,
    }
    summary["passed"] = not benchmark.errors and all(
        group["count"] > 0
        and group["client_p95_ms"] < args.target_ms
        for group in summary["groups"].values()
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
