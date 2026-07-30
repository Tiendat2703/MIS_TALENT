#!/usr/bin/env python3
"""Select one Finance baseline, simulate a cost Crisis, and optionally persist it.

Examples:

    # Inspect Finance packages and editable graph inputs in context session 82.
    .venv/bin/python tests/run_finance_crisis_scenario.py \
        --session-id 82 --list-targets

    # Increase ORD-007 estimated cost by 15% and save to context."FinanceChange".
    .venv/bin/python tests/run_finance_crisis_scenario.py \
        --session-id 82 \
        --contract-id CON-005 \
        --target-key order:ORD-007:estimated_cost \
        --operation INCREASE_PERCENT \
        --value 15 \
        --unit PERCENT

    # Run the same scenario without writing context."FinanceChange".
    .venv/bin/python tests/run_finance_crisis_scenario.py \
        --session-id 82 \
        --target-key cashflow:2026-06:direct_cost \
        --operation INCREASE_PERCENT \
        --value 15 \
        --dry-run

    # Legacy session: explicitly use the current Finance database as baseline.
    .venv/bin/python tests/run_finance_crisis_scenario.py \
        --session-id 92 \
        --backfill-from-current-db \
        --target-key cashflow:2026-06:direct_cost \
        --operation ADD \
        --value 50000000 \
        --unit VND
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import sys
from typing import Any, Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.database.context_store import (
    backfill_finance_baseline,
    load_pipeline_context,
)
from app.schema.calculation_graph import ChangeOperation
from app.schema.crisis_scenario import CrisisScenarioCreateRequest
from app.schema.finance_crisis import FinanceCrisisChange
from app.service.crisis_scenario_service import create_crisis_scenario
from app.tools.FinanceAgent.finance_data import load_all
from app.tools.writeLogs import build_finance_baseline_snapshot


def _parse_value(raw: str) -> str | int | float:
    """Parse CLI JSON scalars while rejecting bool/null/containers."""

    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        value = raw
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
        raise ValueError("--value must be a text or numeric scalar")
    if not isinstance(value, (str, int, float)):
        raise ValueError("--value must be a text or numeric scalar")
    return value


def _target_options(
    finance_pack: Any,
    *,
    contract_id: str | None = None,
) -> list[dict[str, Any]]:
    baseline = getattr(finance_pack, "baseline_inputs", None)
    if not isinstance(baseline, dict) or not baseline:
        raise ValueError(
            "Selected context FinanceBatchPack has no baseline_inputs. "
            "Rerun Finance, or retry this command with "
            "--backfill-from-current-db."
        )

    options: list[dict[str, Any]] = []
    orders = baseline.get("orders")
    if isinstance(orders, list):
        for order in orders:
            if not isinstance(order, dict):
                continue
            order_id = str(order.get("order_id") or "").strip()
            order_contract_id = str(order.get("contract_id") or "").strip()
            if not order_id or order.get("estimated_cost") is None:
                continue
            if contract_id and order_contract_id != contract_id:
                continue
            options.append({
                "target_key": f"order:{order_id}:estimated_cost",
                "target_type": "ORDER_ESTIMATED_COST",
                "contract_id": order_contract_id or None,
                "record_id": order_id,
                "current_value": order["estimated_cost"],
                "unit": "VND",
            })

    # direct_cost is portfolio-scoped. It remains visible when --contract-id is
    # supplied because an order-cost scenario can propagate into this branch.
    cashflow = baseline.get("cashflow")
    if isinstance(cashflow, list):
        for row in cashflow:
            if not isinstance(row, dict):
                continue
            month = str(row.get("month") or "").strip()
            if not month or row.get("direct_cost") is None:
                continue
            options.append({
                "target_key": f"cashflow:{month}:direct_cost",
                "target_type": "CASHFLOW_DIRECT_COST",
                "contract_id": None,
                "record_id": month,
                "current_value": row["direct_cost"],
                "unit": "VND",
            })
    return options


def _print_packages(finance_pack: Any) -> None:
    print("Finance packages:")
    packs = getattr(finance_pack, "packs", [])
    for pack in packs:
        contract_id = getattr(pack, "contract_id", None)
        contract_name = getattr(pack, "contract_name", None)
        label = f" · {contract_name}" if contract_name else ""
        print(f"  - {contract_id}{label}")


def _print_targets(options: Sequence[dict[str, Any]]) -> None:
    print("\nCrisis targets:")
    if not options:
        print("  (none)")
        return
    for index, option in enumerate(options, start=1):
        scope = (
            f"contract={option['contract_id']}"
            if option["contract_id"]
            else "scope=PORTFOLIO"
        )
        print(
            f"  [{index}] {option['target_key']} | {scope} | "
            f"current={option['current_value']} {option['unit']}"
        )


def _resolve_target_key(
    options: Sequence[dict[str, Any]],
    *,
    target_key: str | None,
    target_index: int | None,
) -> str:
    if target_key and target_index is not None:
        raise ValueError("Choose only one of --target-key or --target-index")
    if target_index is not None:
        if not 1 <= target_index <= len(options):
            raise ValueError(
                f"--target-index must be between 1 and {len(options)}"
            )
        return str(options[target_index - 1]["target_key"])
    if target_key:
        known = {str(option["target_key"]) for option in options}
        if target_key not in known:
            raise ValueError(
                "target_key does not exist in the selected Finance baseline"
            )
        return target_key
    raise ValueError("Provide --target-key or --target-index")


def _default_unit(operation: ChangeOperation) -> str:
    if operation in {
        ChangeOperation.INCREASE_PERCENT,
        ChangeOperation.DECREASE_PERCENT,
    }:
        return "PERCENT"
    return "VND"


def _ensure_finance_baseline(
    context: Any,
    *,
    backfill_from_current_db: bool,
    dry_run: bool,
) -> Any:
    """Populate one legacy context from the current Finance database on request."""

    finance_pack = context.finance_pack
    baseline_inputs = getattr(finance_pack, "baseline_inputs", None)
    baseline_metadata = getattr(finance_pack, "baseline_metadata", None)
    if baseline_inputs and baseline_metadata:
        return context

    if not backfill_from_current_db:
        raise ValueError(
            "Selected context FinanceBatchPack has no complete baseline snapshot. "
            "Rerun Finance, or retry this command with "
            "--backfill-from-current-db."
        )
    if baseline_inputs or baseline_metadata:
        raise ValueError(
            "Selected context has a partially populated Finance baseline. "
            "Refusing to overwrite it; rerun Finance to create a clean context."
        )

    print(
        "WARNING: Backfilling this legacy session from the CURRENT Finance "
        "database. It may not match the data at the original run time.",
        file=sys.stderr,
    )
    snapshot = build_finance_baseline_snapshot(load_all())
    metadata = dict(snapshot["baseline_metadata"])
    metadata.update({
        "baseline_origin": "BACKFILL_CURRENT_DATABASE",
        "backfilled_at": datetime.now(UTC).isoformat(),
        "backfilled_for_session_id": context.session_id,
        "historical_fidelity": "CURRENT_DATABASE_NOT_ORIGINAL_RUN",
    })

    if dry_run:
        finance_pack.baseline_inputs = snapshot["baseline_inputs"]
        finance_pack.baseline_metadata = metadata
    else:
        context.finance_pack = backfill_finance_baseline(
            context.session_id,
            baseline_inputs=snapshot["baseline_inputs"],
            baseline_metadata=metadata,
        )
    return context


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run a graph-aware Finance cost Crisis from public.context and "
            'optionally save the comparison to context."FinanceChange".'
        )
    )
    parser.add_argument(
        "--session-id",
        type=int,
        required=True,
        help="public.context.session_id containing the baseline FinanceBatchPack",
    )
    parser.add_argument(
        "--contract-id",
        help="Optional Finance package/contract filter, for example CON-005",
    )
    parser.add_argument(
        "--list-targets",
        action="store_true",
        help="List packages and editable estimated_cost/direct_cost targets, then exit",
    )
    parser.add_argument("--target-key", help="Exact canonical calculation graph key")
    parser.add_argument(
        "--target-index",
        type=int,
        help="1-based target number printed by --list-targets",
    )
    parser.add_argument(
        "--operation",
        choices=[operation.value for operation in ChangeOperation],
        help="SET, ADD, SUBTRACT, INCREASE_PERCENT, or DECREASE_PERCENT",
    )
    parser.add_argument("--value", help="Change operand, for example 15 or 50000000")
    parser.add_argument(
        "--unit",
        help="Defaults to PERCENT for percent operations, otherwise VND",
    )
    parser.add_argument("--scenario-id", help="Optional stable scenario identifier")
    parser.add_argument("--change-id", default="CHG-CLI-001")
    parser.add_argument("--source-text", help="Audit text describing the Crisis")
    parser.add_argument(
        "--parse-confidence",
        type=float,
        default=1.0,
    )
    parser.add_argument("--max-depth", type=int, default=6)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help='Calculate without updating context."FinanceChange"',
    )
    parser.add_argument(
        "--backfill-from-current-db",
        action="store_true",
        help=(
            "For a legacy context without baseline_inputs, explicitly snapshot "
            "the current Finance database. This is not a historical reconstruction."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the complete scenario JSON instead of a compact summary",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        help="Optionally write the complete returned scenario to a local JSON file",
    )
    return parser


def _print_result(result: Any, *, persisted: bool) -> None:
    finance = result.finance_result
    print("\nFinance Crisis result:")
    print(f"  scenario_id: {result.scenario_id}")
    print(f"  saved_to_context.FinanceChange: {persisted}")
    print(f"  target_key: {finance.target_key}")
    print(f"  before: {finance.before.target_value}")
    print(f"  after: {finance.after.target_value}")
    print(f"  delta: {finance.deltas.target_value}")
    print(f"  calculators: {', '.join(finance.calculators_run)}")
    print(
        "  impacted_nodes: "
        + ", ".join(
            node["canonical_key"]
            for node in result.graph_impact["impacted_nodes"]
        )
    )
    if finance.allocation is not None:
        allocations = ", ".join(
            f"{row.month}={row.delta}"
            for row in finance.allocation.months
        )
        print(f"  allocation: {allocations}")
    if persisted:
        print(
            "  compare: finance_pack.baseline_inputs ↔ "
            "FinanceChange.scenarios[].result_payload."
            "finance_result.scenario_inputs"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        context = load_pipeline_context(args.session_id)
        context = _ensure_finance_baseline(
            context,
            backfill_from_current_db=args.backfill_from_current_db,
            dry_run=args.dry_run,
        )
        finance_pack = context.finance_pack
        contract_ids = set(finance_pack.contract_ids)
        if args.contract_id and args.contract_id not in contract_ids:
            raise ValueError(
                f"contract_id {args.contract_id!r} is not in FinanceBatchPack; "
                f"available={sorted(contract_ids)}"
            )

        options = _target_options(
            finance_pack,
            contract_id=args.contract_id,
        )
        if args.list_targets:
            _print_packages(finance_pack)
            _print_targets(options)
            return 0

        if args.operation is None or args.value is None:
            raise ValueError(
                "--operation and --value are required when running a scenario"
            )
        target_key = _resolve_target_key(
            options,
            target_key=args.target_key,
            target_index=args.target_index,
        )
        operation = ChangeOperation(args.operation)
        value = _parse_value(args.value)
        unit = args.unit or _default_unit(operation)
        source_text = args.source_text or (
            f"CLI scenario: {target_key} {operation.value} {value} {unit}"
        )
        request = CrisisScenarioCreateRequest(
            scenario_id=args.scenario_id,
            baseline_session_id=args.session_id,
            graph_id=f"CALC-RUN-{args.session_id}",
            change=FinanceCrisisChange(
                change_id=args.change_id,
                target_key=target_key,
                operation=operation,
                value=value,
                unit=unit,
                source_text=source_text,
                parse_confidence=args.parse_confidence,
            ),
            max_depth=args.max_depth,
        )
        result = create_crisis_scenario(
            request,
            context_record=context,
            persist=not args.dry_run,
        )
        serialized = (
            result.model_dump_json(indent=2)
            if args.output_json or args.json
            else None
        )
        if args.output_json and serialized is not None:
            args.output_json.write_text(serialized + "\n", encoding="utf-8")
        if args.json and serialized is not None:
            print(serialized)
        else:
            _print_result(result, persisted=not args.dry_run)
        return 0
    except (LookupError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
