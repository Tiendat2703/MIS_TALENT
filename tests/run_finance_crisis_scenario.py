#!/usr/bin/env python3
"""Select one Finance baseline, simulate Crises, and optionally persist them.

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

    # Apply two independent changes atomically as one scenario.
    .venv/bin/python tests/run_finance_crisis_scenario.py \
        --session-id 92 \
        --allow-stacked-cost-effects \
        --change order:ORD-007:estimated_cost ADD 5000000 VND \
        --change cashflow:2026-06:direct_cost ADD 2000000 VND

    # Replace the contract's financing/payment method. This does not move
    # monthly cashflow; invoice due dates are a separate Crisis target.
    .venv/bin/python tests/run_finance_crisis_scenario.py \
        --session-id <FINANCE_BASELINE_V2_SESSION_ID> \
        --target-key contract:CON-005:payment_terms \
        --operation REPLACE \
        --value "Working capital 40%" \
        --unit TEXT
"""

from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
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
from app.schema.crisis_scenario import (
    CrisisBatchScenarioCreateRequest,
    CrisisScenarioCreateRequest,
)
from app.schema.finance_crisis import FinanceCrisisChange
from app.service.crisis_scenario_service import (
    create_crisis_batch_scenario,
    create_crisis_scenario,
)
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

    contracts = baseline.get("contracts")
    allowed_contract_ids = {
        str(value) for value in getattr(finance_pack, "contract_ids", [])
    }
    if isinstance(contracts, list):
        for contract in contracts:
            if not isinstance(contract, dict):
                continue
            record_contract_id = str(
                contract.get("contract_id") or ""
            ).strip()
            payment_terms = contract.get("payment_terms")
            if (
                not record_contract_id
                or not isinstance(payment_terms, str)
                or not payment_terms.strip()
            ):
                continue
            if (
                allowed_contract_ids
                and record_contract_id not in allowed_contract_ids
            ):
                continue
            if contract_id and record_contract_id != contract_id:
                continue
            options.append({
                "target_key": (
                    f"contract:{record_contract_id}:payment_terms"
                ),
                "target_type": "CONTRACT_PAYMENT_TERMS",
                "contract_id": record_contract_id,
                "record_id": record_contract_id,
                "current_value": payment_terms,
                "unit": "TEXT",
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


def _default_unit(
    operation: ChangeOperation,
    *,
    target_type: str,
) -> str:
    if target_type == "CONTRACT_PAYMENT_TERMS":
        return "TEXT"
    if operation in {
        ChangeOperation.INCREASE_PERCENT,
        ChangeOperation.DECREASE_PERCENT,
    }:
        return "PERCENT"
    return "VND"


def _validate_change_mode(args: argparse.Namespace) -> None:
    """Reject ambiguous combinations of repeatable and legacy change flags."""

    if not args.change:
        return
    mixed_flags = [
        flag
        for flag, value in (
            ("--target-key", args.target_key),
            ("--target-index", args.target_index),
            ("--operation", args.operation),
            ("--value", args.value),
            ("--unit", args.unit),
        )
        if value is not None
    ]
    if mixed_flags:
        raise ValueError(
            "--change cannot be combined with legacy change flags: "
            + ", ".join(mixed_flags)
        )


def _build_repeated_changes(
    raw_changes: Sequence[Sequence[str]],
    *,
    options: Sequence[dict[str, Any]],
    source_text: str | None,
    parse_confidence: float,
) -> list[FinanceCrisisChange]:
    """Validate and normalize repeatable ``--change`` groups."""

    known_targets = {
        str(option["target_key"]): option
        for option in options
    }
    changes: list[FinanceCrisisChange] = []
    for sequence, raw_change in enumerate(raw_changes, start=1):
        target_key, raw_operation, raw_value, unit = raw_change
        option = known_targets.get(target_key)
        if option is None:
            raise ValueError(
                "target_key does not exist in the selected Finance baseline: "
                f"{target_key}"
            )
        try:
            operation = ChangeOperation(raw_operation)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in ChangeOperation)
            raise ValueError(
                f"Unsupported operation {raw_operation!r}; allowed={allowed}"
            ) from exc
        value = _parse_value(raw_value)
        audit_text = source_text or (
            f"CLI scenario: {target_key} {operation.value} {value} {unit}"
        )
        changes.append(
            FinanceCrisisChange(
                change_id=f"CHG-CLI-{sequence:03d}",
                target_key=target_key,
                operation=operation,
                value=value,
                unit=unit,
                crisis_field=(
                    "payment_change"
                    if option["target_type"]
                    == "CONTRACT_PAYMENT_TERMS"
                    else "cost_change"
                ),
                source_text=audit_text,
                parse_confidence=parse_confidence,
            )
        )
    return changes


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
    current_finance_data = load_all()
    current_finance_data["invoice_reference_date"] = date.today().isoformat()
    snapshot = build_finance_baseline_snapshot(current_finance_data)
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
            "Run a graph-aware Finance Crisis from public.context and "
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
        help=(
            "List editable estimated_cost, direct_cost and payment_terms "
            "targets, then exit"
        ),
    )
    parser.add_argument("--target-key", help="Exact canonical calculation graph key")
    parser.add_argument(
        "--target-index",
        type=int,
        help="1-based target number printed by --list-targets",
    )
    parser.add_argument(
        "--change",
        action="append",
        nargs=4,
        metavar=("TARGET_KEY", "OPERATION", "VALUE", "UNIT"),
        help=(
            "Repeatable atomic change. One occurrence uses the single-change "
            "service; two or more run one combined batch scenario."
        ),
    )
    parser.add_argument(
        "--operation",
        choices=[operation.value for operation in ChangeOperation],
        help=(
            "Cost: SET/ADD/SUBTRACT/INCREASE_PERCENT/DECREASE_PERCENT; "
            "payment_terms: REPLACE"
        ),
    )
    parser.add_argument(
        "--value",
        help=(
            "Change operand, for example 15, 50000000, or a replacement "
            "payment-terms string"
        ),
    )
    parser.add_argument(
        "--unit",
        help=(
            "Defaults to TEXT for payment_terms, PERCENT for percent "
            "operations, otherwise VND"
        ),
    )
    parser.add_argument("--scenario-id", help="Optional stable scenario identifier")
    parser.add_argument("--change-id", default="CHG-CLI-001")
    parser.add_argument("--source-text", help="Audit text describing the Crisis")
    parser.add_argument(
        "--parse-confidence",
        type=float,
        default=1.0,
    )
    parser.add_argument(
        "--allow-stacked-cost-effects",
        action="store_true",
        help=(
            "Acknowledge that order estimated-cost propagation and an explicit "
            "cashflow direct-cost change may stack in the same batch."
        ),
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


def _trace_json(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _print_execution_trace(result: Any) -> None:
    execution = getattr(result, "execution", None)
    finance = result.finance_result

    print("\nCrisis execution trace:")
    if execution is not None:
        print(f"  mode: {execution.mode}")
        print(
            "  finance_sdk_agent_called: "
            f"{execution.finance_sdk_agent_called}"
        )
        print(f"  graph_mode: {execution.graph_mode}")
        for step in execution.steps:
            print(
                f"  [{step.sequence:02d}] {step.stage} | "
                f"{step.status}"
            )
            print(f"       component: {step.component}")
            print(f"       details: {_trace_json(step.details)}")
    else:
        # Compatibility for lightweight test doubles and historical callers.
        print("  (scenario-level trace unavailable)")

    print("\nFinance calculation trace:")
    print(
        "  execution_mode: "
        f"{getattr(finance, 'execution_mode', 'UNKNOWN')}"
    )
    print(
        "  finance_sdk_agent_called: "
        f"{getattr(finance, 'finance_sdk_agent_called', False)}"
    )
    batch_changes = getattr(finance, "changes", None)
    if batch_changes is not None:
        print(f"  batch_change_outcomes: {len(batch_changes)}")
        for outcome in batch_changes:
            print(
                f"    [{outcome.application_sequence:02d}] "
                f"{outcome.change_id} | {outcome.target_key} | "
                f"delta={outcome.change_delta}"
            )
    calculation_trace = getattr(finance, "calculation_trace", [])
    if not calculation_trace:
        print("  (calculation trace unavailable)")
        return
    for step in calculation_trace:
        print(
            f"  [{step.sequence:02d}] {step.stage} | "
            f"{step.status}"
        )
        print(f"       component: {step.component}")
        print(f"       inputs: {_trace_json(step.inputs)}")
        print(f"       outputs: {_trace_json(step.outputs)}")


def _print_result(result: Any, *, persisted: bool) -> None:
    finance = result.finance_result
    print("\nFinance Crisis result:")
    print(f"  scenario_id: {result.scenario_id}")
    print(f"  status: {getattr(result, 'status', 'COMPLETE')}")
    print(f"  saved_to_context.FinanceChange: {persisted}")
    batch_changes = getattr(finance, "changes", None)
    if batch_changes is None:
        print(f"  target_key: {finance.target_key}")
        print(f"  before: {finance.before.target_value}")
        print(f"  after: {finance.after.target_value}")
        print(f"  delta: {finance.deltas.target_value}")
        payment_terms = getattr(finance, "payment_terms", None)
        if payment_terms is not None:
            print(
                "  payment_terms_cashflow_effect: "
                f"{payment_terms.cashflow_effect}"
            )
            print(
                "  requires_confirmation: "
                f"{payment_terms.requires_confirmation}"
            )
            if payment_terms.confirmation_reason:
                print(
                    "  confirmation_reason: "
                    f"{payment_terms.confirmation_reason}"
                )
    else:
        print(f"  changes: {len(batch_changes)}")
        print(
            "  stacked_cost_effects_applied: "
            f"{finance.stacked_cost_effects_applied}"
        )
        for outcome in batch_changes:
            print(
                f"  [{outcome.application_sequence:02d}] "
                f"{outcome.change_id} | {outcome.target_key}"
            )
            print(
                "       baseline_before="
                f"{outcome.baseline_before} "
                f"change_after={outcome.change_after} "
                f"delta={outcome.change_delta} "
                f"scenario_after={outcome.scenario_after}"
            )
            if outcome.allocation is not None:
                allocations = ", ".join(
                    f"{row.month}={row.delta}"
                    for row in outcome.allocation.months
                )
                print(f"       allocation: {allocations}")
            payment_terms = getattr(outcome, "payment_terms", None)
            if payment_terms is not None:
                print(
                    "       payment_terms_cashflow_effect="
                    f"{payment_terms.cashflow_effect} "
                    "requires_confirmation="
                    f"{payment_terms.requires_confirmation}"
                )
                if payment_terms.confirmation_reason:
                    print(
                        "       confirmation_reason="
                        f"{payment_terms.confirmation_reason}"
                    )
    print(f"  calculators: {', '.join(finance.calculators_run)}")
    print(
        "  impacted_nodes: "
        + ", ".join(
            node["canonical_key"]
            for node in result.graph_impact["impacted_nodes"]
        )
    )
    if batch_changes is None and finance.allocation is not None:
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
        _validate_change_mode(args)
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

        graph_id = f"CALC-RUN-{args.session_id}"
        persist = not args.dry_run
        if args.change:
            changes = _build_repeated_changes(
                args.change,
                options=options,
                source_text=args.source_text,
                parse_confidence=args.parse_confidence,
            )
            if len(changes) == 1:
                request = CrisisScenarioCreateRequest(
                    scenario_id=args.scenario_id,
                    baseline_session_id=args.session_id,
                    graph_id=graph_id,
                    change=changes[0],
                    max_depth=args.max_depth,
                )
                result = create_crisis_scenario(
                    request,
                    context_record=context,
                    persist=persist,
                )
            else:
                batch_request = CrisisBatchScenarioCreateRequest(
                    scenario_id=args.scenario_id,
                    baseline_session_id=args.session_id,
                    graph_id=graph_id,
                    changes=changes,
                    allow_stacked_cost_effects=(
                        args.allow_stacked_cost_effects
                    ),
                    max_depth=args.max_depth,
                )
                result = create_crisis_batch_scenario(
                    batch_request,
                    context_record=context,
                    persist=persist,
                )
        else:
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
            selected_option = next(
                option
                for option in options
                if option["target_key"] == target_key
            )
            unit = args.unit or _default_unit(
                operation,
                target_type=str(selected_option["target_type"]),
            )
            source_text = args.source_text or (
                f"CLI scenario: {target_key} {operation.value} {value} {unit}"
            )
            request = CrisisScenarioCreateRequest(
                scenario_id=args.scenario_id,
                baseline_session_id=args.session_id,
                graph_id=graph_id,
                change=FinanceCrisisChange(
                    change_id=args.change_id,
                    target_key=target_key,
                    operation=operation,
                    value=value,
                    unit=unit,
                    crisis_field=(
                        "payment_change"
                        if selected_option["target_type"]
                        == "CONTRACT_PAYMENT_TERMS"
                        else "cost_change"
                    ),
                    source_text=source_text,
                    parse_confidence=args.parse_confidence,
                ),
                max_depth=args.max_depth,
            )
            result = create_crisis_scenario(
                request,
                context_record=context,
                persist=persist,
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
            _print_execution_trace(result)
            _print_result(result, persisted=persist)
        return 0
    except (LookupError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
