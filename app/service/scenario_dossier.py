"""Compute what actually differs between a baseline and its Crisis scenario.

This is the evidence half of the Analyze panel. It is deliberately deterministic
and deliberately *discovered* rather than declared: numeric figures are found by
walking both packs and keeping whatever differs, so a Crisis Card type nobody
anticipated still produces a full dossier without a code change. A hand-written
list of "the metrics that matter" would silently omit exactly the figure a new
card moves.

Nothing here calls a model. If the writing step later fails, this still renders.
"""

from __future__ import annotations

from typing import Any

from app.schema.scenario_analysis import (
    DossierAssumptionShift,
    DossierDecisionShift,
    DossierFieldChange,
    DossierMetricDelta,
    DossierMetricHeld,
    DossierRuleShift,
    ScenarioChangeDossier,
)

# Labels for figures the workbook exposes. A key absent from here still appears,
# under its raw name: an unlabelled number beats a missing one.
_METRIC_LABELS: dict[str, tuple[str, str]] = {
    "max_reserve_gap": ("Thiếu hụt dự trữ lớn nhất", "currency"),
    "funding_need": ("Nhu cầu vốn danh mục", "currency"),
    "minimum_liquidity_need": ("Thanh khoản tối thiểu cần có", "currency"),
    "months_below_reserve": ("Số tháng dưới ngưỡng dự trữ", "count"),
    "months_negative_cash": ("Số tháng tiền mặt âm", "count"),
    "negative_cash_months": ("Số tháng tiền mặt âm", "count"),
    "months_below_reserve_count": ("Số tháng dưới ngưỡng dự trữ", "count"),
    "projected_closing_cash": ("Tồn quỹ dự kiến", "currency"),
    "cash_reserve_minimum": ("Ngưỡng dự trữ tối thiểu", "currency"),
    "gross_margin": ("Biên lợi nhuận đã ký", "rate"),
    "expected_gross_margin_rate": ("Biên lợi nhuận đã ký", "rate"),
    # A cost card moves the recalculated margin, so these are the rows the panel
    # leads with; without a label they would surface as raw English keys.
    "allocated_order_margin_rate": ("Biên lợi nhuận tính lại", "rate"),
    "allocated_order_margin_amount": ("Lợi nhuận gộp tính lại", "currency"),
    "allocated_order_cost": ("Chi phí thực hiện đơn hàng", "currency"),
    "allocated_order_revenue": ("Doanh thu đơn hàng", "currency"),
    "margin_pct": ("Biên lợi nhuận tính lại", "rate"),
    "margin_amount": ("Lợi nhuận gộp tính lại", "currency"),
    "portfolio_margin_pct": ("Biên lợi nhuận toàn danh mục", "rate"),
    "portfolio_margin_amount": ("Lợi nhuận gộp toàn danh mục", "currency"),
    "portfolio_cost": ("Tổng chi phí danh mục", "currency"),
    "portfolio_revenue": ("Tổng doanh thu danh mục", "currency"),
    "margin_gap": ("Chênh lệch so với biên mục tiêu", "rate"),
    "contract_value": ("Giá trị hợp đồng", "currency"),
    "delivery_delay_days": ("Số ngày giao trễ", "days"),
    "requested_amount": ("Số tiền đề nghị tài trợ", "currency"),
    "invoice_amount": ("Số tiền thu theo hóa đơn", "currency"),
    "expected_cash_in": ("Tiền thu dự kiến", "currency"),
    "expected_cash_out": ("Tiền chi dự kiến", "currency"),
    "late_delivery_penalty_exposure": ("Phơi nhiễm phạt chậm giao", "currency"),
}

_DECISION_LABELS: dict[str, str] = {
    "recommended_option": "Khuyến nghị",
    "accept_opportunity": "Có nhận hợp đồng",
    "capital_need": "Nhu cầu vốn của hợp đồng",
    "funding_need_type": "Hình thức tài trợ",
    "selected_bank_product_id": "Sản phẩm ngân hàng",
    "selected_bank_product_name": "Tên sản phẩm",
    "review_priority": "Mức ưu tiên rà soát",
    "decision_status": "Trạng thái quyết định",
    "risk_assessment_status": "Trạng thái đánh giá rủi ro",
    "protective_condition": "Điều kiện bảo vệ",
    "requires_founder_confirmation": "Cần founder xác nhận",
    "bank_precheck_status": "Trạng thái pre-check ngân hàng",
}

_CHANGE_LABELS: dict[str, str] = {
    "ORDER_DUE_DATE": "Ngày giao đơn hàng",
    "CONTRACT_END_DATE": "Ngày kết thúc hợp đồng",
    "INVOICE_DUE_DATE": "Ngày đến hạn hóa đơn",
    "ORDER_ESTIMATED_COST": "Chi phí ước tính đơn hàng",
    "CONTRACT_PAYMENT_TERMS": "Điều khoản thanh toán",
    "CASHFLOW_DIRECT_COST": "Chi phí trực tiếp theo tháng",
}


def _portfolio_section(batch: Any, section: str) -> Any:
    """One section of the company-wide analysis, or nothing if the shape is off."""
    if not isinstance(batch, dict):
        return None
    portfolio = batch.get("portfolio_analysis")
    return portfolio.get(section) if isinstance(portfolio, dict) else None


def _pack_for(batch: Any, contract_id: str | None) -> dict[str, Any]:
    """Pick this contract's pack out of a batch, tolerating any shape.

    The panel explains a run; a pack stored in an unexpected shape should cost
    the reader that explanation, not raise out of the endpoint.
    """
    if not isinstance(batch, dict):
        return {}
    packs = [item for item in batch.get("packs") or [] if isinstance(item, dict)]
    if contract_id:
        for item in packs:
            if item.get("contract_id") == contract_id:
                return item
    return packs[0] if packs else {}


# Plumbing that differs without meaning anything to a reader: identifiers,
# counters over internal lists, hashes. Everything else is kept, so a figure the
# workbook gains later still surfaces on its own.
_INTERNAL_KEY_MARKERS = (
    "_id",
    "_ids",
    "_hash",
    "schema_version",
    "session_id",
    "generated_at",
    "record_ids",
    "source_record",
)


def _is_internal(key: str) -> bool:
    lowered = key.casefold()
    return any(marker in lowered for marker in _INTERNAL_KEY_MARKERS)


def _dedupe_metrics(
    metrics: list[DossierMetricDelta],
) -> list[DossierMetricDelta]:
    """Collapse the several names the packs give one figure.

    ``max_reserve_gap``, ``maximum_reserve_gap``, ``reserve_gap``,
    ``minimum_liquidity_need`` and ``funding_need`` all carry the same number in
    a liquidity brief. Listing five rows for one fact makes the panel look padded
    and gives the model five chances to describe the same movement differently.
    Keep the named one; drop the aliases.
    """

    by_movement: dict[tuple[Any, Any], DossierMetricDelta] = {}
    for metric in metrics:
        movement = (metric.before, metric.after)
        current = by_movement.get(movement)
        if current is None:
            by_movement[movement] = metric
            continue
        # A key with a real label beats a raw one; between two labelled keys the
        # first encountered wins, which follows the packs' own ordering.
        current_named = current.key in _METRIC_LABELS
        candidate_named = metric.key in _METRIC_LABELS
        if candidate_named and not current_named:
            by_movement[movement] = metric
    return list(by_movement.values())


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _metric(key: str, before: Any, after: Any) -> DossierMetricDelta | None:
    """Keep one figure only when it genuinely moved."""
    # A list of months is reported as its length: "four negative months" is the
    # decision-relevant fact, and the month names are already on the chart.
    if _is_internal(key):
        return None
    if isinstance(before, list) or isinstance(after, list):
        # A list is reported as its length, but only when both sides carry one.
        # One pack shape holding the field and the other omitting it would read
        # as "0 → 4 negative months", which is not what happened.
        if not (isinstance(before, list) and isinstance(after, list)):
            return None
        before, after = len(before), len(after)
    before_number, after_number = _number(before), _number(after)
    if before_number is None and after_number is None:
        return None
    if before_number == after_number:
        return None
    label, unit = _METRIC_LABELS.get(key, (key, "text"))
    delta = (
        round(after_number - before_number, 2)
        if before_number is not None and after_number is not None
        else None
    )
    return DossierMetricDelta(
        key=key,
        label=label,
        before=before_number,
        after=after_number,
        delta=delta,
        unit=unit,  # type: ignore[arg-type]
    )


def _walk_held(before: Any, after: Any, prefix: str = "") -> list[DossierMetricHeld]:
    """Find the named figures both sides agree on.

    Only keys the dossier already knows how to label are kept. That is the same
    judgement ``_METRIC_LABELS`` already encodes about which numbers are worth
    naming, so nothing new decides what counts as meaningful, and the internal
    plumbing every pack carries stays out.
    """
    found: list[DossierMetricHeld] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before.keys() & after.keys():
            found.extend(_walk_held(before.get(key), after.get(key), key))
        return found
    if not prefix or prefix not in _METRIC_LABELS or _is_internal(prefix):
        return []
    if isinstance(before, list) and isinstance(after, list):
        before, after = len(before), len(after)
    before_number, after_number = _number(before), _number(after)
    if before_number is None or before_number != after_number:
        return []
    label, unit = _METRIC_LABELS[prefix]
    return [
        DossierMetricHeld(
            key=prefix,
            label=label,
            value=before_number,
            unit=unit,  # type: ignore[arg-type]
        )
    ]


def _dedupe_held(items: list[DossierMetricHeld]) -> list[DossierMetricHeld]:
    """One row per (label, value); the packs repeat a figure under many paths."""
    seen: dict[tuple[str, Any], DossierMetricHeld] = {}
    for item in items:
        seen.setdefault((item.label, item.value), item)
    return list(seen.values())


def _walk_numbers(before: Any, after: Any, prefix: str = "") -> list[DossierMetricDelta]:
    """Find every differing number in two mirrored structures."""
    found: list[DossierMetricDelta] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before.keys() | after.keys():
            found.extend(
                _walk_numbers(before.get(key), after.get(key), key)
            )
        return found
    delta = _metric(prefix, before, after) if prefix else None
    return [delta] if delta is not None else []


def build_change_dossier(
    comparison: dict[str, Any],
    *,
    contract_id: str | None = None,
    causal_chain: list[str] | None = None,
) -> ScenarioChangeDossier:
    """Assemble the evidence the Analyze panel explains."""

    before, after = comparison.get("before") or {}, comparison.get("after") or {}
    before_finance = _pack_for(before.get("finance_pack"), contract_id)
    after_finance = _pack_for(after.get("finance_pack"), contract_id)
    resolved_contract_id = (
        contract_id
        or after_finance.get("contract_id")
        or before_finance.get("contract_id")
    )

    announced = [
        DossierFieldChange(
            label=_CHANGE_LABELS.get(
                str(item.get("business_field") or ""),
                str(item.get("business_field") or item.get("target_column") or "Thay đổi"),
            ),
            crisis_field=item.get("crisis_field"),
            target_column=item.get("target_column"),
            before=item.get("before_value"),
            after=item.get("after_value"),
        )
        for item in comparison.get("changes") or []
        if isinstance(item, dict)
    ]

    metrics: dict[str, DossierMetricDelta] = {}
    held: list[DossierMetricHeld] = list(
        _walk_held(before_finance, after_finance)
    )
    for delta in _walk_numbers(before_finance, after_finance):
        metrics.setdefault(delta.key, delta)
    for side_key in ("liquidity_brief", "margin_analysis"):
        before_side = _portfolio_section(before.get("finance_pack"), side_key)
        after_side = _portfolio_section(after.get("finance_pack"), side_key)
        held.extend(_walk_held(before_side, after_side))
        for delta in _walk_numbers(before_side, after_side):
            metrics.setdefault(delta.key, delta)

    before_risk = _pack_for(before.get("risk_pack"), contract_id)
    after_risk = _pack_for(after.get("risk_pack"), contract_id)
    before_rules = {
        (item.get("rule_id"), item.get("scope")): item
        for item in before_risk.get("rule_evaluations") or []
    }
    after_rules = {
        (item.get("rule_id"), item.get("scope")): item
        for item in after_risk.get("rule_evaluations") or []
    }
    rule_shifts = []
    for key in sorted(before_rules.keys() | after_rules.keys(), key=lambda k: (str(k[0]), str(k[1]))):
        was, now = before_rules.get(key, {}), after_rules.get(key, {})
        if (
            was.get("status") == now.get("status")
            and str(was.get("observed_value")) == str(now.get("observed_value"))
        ):
            continue
        rule_shifts.append(
            DossierRuleShift(
                rule_id=str(key[0]),
                scope=str(key[1]),
                status_before=was.get("status"),
                status_after=now.get("status"),
                observed_before=(
                    None if was.get("observed_value") is None
                    else str(was.get("observed_value"))
                ),
                observed_after=(
                    None if now.get("observed_value") is None
                    else str(now.get("observed_value"))
                ),
                severity=now.get("severity") or was.get("severity"),
                message_after=now.get("message"),
            )
        )
        for metric in now.get("observed_metrics") or []:
            delta = _metric(
                str(metric.get("metric")),
                next(
                    (
                        item.get("value")
                        for item in was.get("observed_metrics") or []
                        if item.get("metric") == metric.get("metric")
                    ),
                    None,
                ),
                metric.get("value"),
            )
            if delta is not None:
                metrics.setdefault(delta.key, delta)

    def _decision(batch: Any) -> dict[str, Any]:
        if not isinstance(batch, dict):
            return {}
        items = [
            item for item in batch.get("decisions") or [] if isinstance(item, dict)
        ]
        for item in items:
            if not contract_id or item.get("contract_id") == contract_id:
                return item
        return items[0] if items else {}

    before_decision, after_decision = (
        _decision(before.get("decision_pack")),
        _decision(after.get("decision_pack")),
    )
    decision_shifts = [
        DossierDecisionShift(
            field=field,
            label=label,
            before=None if before_decision.get(field) is None else str(before_decision.get(field)),
            after=None if after_decision.get(field) is None else str(after_decision.get(field)),
        )
        for field, label in _DECISION_LABELS.items()
        if str(before_decision.get(field)) != str(after_decision.get(field))
    ]

    before_assumptions = {
        item.get("assumption_id"): item for item in before_risk.get("assumptions") or []
    }
    after_assumptions = {
        item.get("assumption_id"): item for item in after_risk.get("assumptions") or []
    }
    assumption_shifts = [
        DossierAssumptionShift(
            assumption_id=str(key),
            statement=str(
                (after_assumptions.get(key) or before_assumptions.get(key) or {}).get(
                    "statement", ""
                )
            ),
            presence=(
                "ADDED" if key not in before_assumptions
                else "REMOVED" if key not in after_assumptions
                else "UNCHANGED"
            ),
        )
        for key in sorted(
            (before_assumptions.keys() | after_assumptions.keys()), key=str
        )
    ]

    # Naming what could not be measured keeps the model from inventing it.
    unquantified: list[str] = []
    moved_orders = {
        str(item.target_column or "").split(":")[1]
        for item in announced
        if str(item.target_column or "").startswith("order:")
    }
    billed_orders = {
        str(item.target_column or "").split(":")[1]
        for item in announced
        if str(item.target_column or "").startswith("invoice:")
    }
    for order_id in sorted(moved_orders):
        if not billed_orders:
            unquantified.append(
                f"{order_id} chưa có hóa đơn trong 07_INVOICES nên hệ quả về thời "
                "điểm thu tiền chưa lượng hóa được."
            )
            break

    return ScenarioChangeDossier(
        scenario_id=str(comparison.get("scenario_id") or ""),
        baseline_session_id=int(comparison.get("baseline_session_id") or 0),
        contract_id=resolved_contract_id,
        announced_changes=announced,
        metric_deltas=sorted(
            _dedupe_metrics(list(metrics.values())),
            key=lambda item: abs(item.delta or 0),
            reverse=True,
        ),
        metrics_held=sorted(_dedupe_held(held), key=lambda item: item.label),
        rule_shifts=rule_shifts,
        decision_shifts=decision_shifts,
        assumption_shifts=assumption_shifts,
        causal_chain=list(causal_chain or []),
        unquantified=unquantified,
    )


__all__ = ["build_change_dossier"]
