import type {
  ApprovalReference,
  CashflowPoint,
  CrisisChangeAudit,
  DashboardMetric,
  JsonRecord,
  PackSet,
  ScenarioDashboardModel,
} from "./scenario-dashboard-types";

function record(value: unknown): JsonRecord | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as JsonRecord
    : null;
}

function records(value: unknown): JsonRecord[] {
  return Array.isArray(value)
    ? value.map(record).filter((item): item is JsonRecord => item !== null)
    : [];
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function number(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function boolean(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

function at(source: JsonRecord | null, ...path: string[]): unknown {
  let current: unknown = source;
  for (const key of path) {
    const currentRecord = record(current);
    if (!currentRecord || !(key in currentRecord)) return undefined;
    current = currentRecord[key];
  }
  return current;
}

function firstNumber(...values: unknown[]): number | null {
  for (const value of values) {
    const resolved = number(value);
    if (resolved !== null) return resolved;
  }
  return null;
}

function firstText(...values: unknown[]): string | null {
  for (const value of values) {
    const resolved = text(value);
    if (resolved !== null) return resolved;
  }
  return null;
}

function findPack(pack: JsonRecord | null | undefined, key: string, contractId: string): JsonRecord | null {
  const candidates = records(pack?.[key]);
  return candidates.find((item) => text(item.contract_id) === contractId) ?? null;
}

function metric(
  key: string,
  label: string,
  value: number | null,
  format: DashboardMetric["format"],
): DashboardMetric {
  return { key, label, value, format };
}

function cashflowSeries(financePack: JsonRecord | null): CashflowPoint[] {
  return records(at(financePack, "baseline_inputs", "cashflow"))
    .map((item) => ({
      month: firstText(item.month, item.period, item.date) ?? "—",
      projectedClosingCash: firstNumber(item.projected_closing_cash, item.closing_cash),
      cashReserveMinimum: firstNumber(item.cash_reserve_minimum, item.reserve_minimum),
      expectedCashIn: firstNumber(item.expected_cash_in, item.cash_in),
      expectedCashOut: firstNumber(item.expected_cash_out, item.cash_out),
    }))
    .filter((item) => (
      item.projectedClosingCash !== null
      || item.cashReserveMinimum !== null
      || item.expectedCashIn !== null
      || item.expectedCashOut !== null
    ));
}

export function buildScenarioDashboardModel({
  packs,
  contractId,
  label,
  approval,
}: {
  packs: PackSet | null;
  contractId: string;
  label: "Before" | "After";
  approval?: ApprovalReference;
}): ScenarioDashboardModel {
  const financeBatch = record(packs?.finance_pack);
  const riskBatch = record(packs?.risk_pack);
  const decisionBatch = record(packs?.decision_pack);
  const finance = findPack(financeBatch, "packs", contractId);
  const risk = findPack(riskBatch, "packs", contractId);
  const decision = findPack(decisionBatch, "decisions", contractId);
  const details = record(finance?.finance_details);
  const economics = record(details?.contract_economics);
  const funding = record(details?.funding_need);
  const cashflow = cashflowSeries(financeBatch);
  const finalCash = [...cashflow]
    .reverse()
    .find((item) => item.projectedClosingCash !== null)?.projectedClosingCash ?? null;
  const evaluations = records(risk?.rule_evaluations);
  const triggered = evaluations.filter((item) => text(item.status) === "TRIGGERED");
  const riskSummary = record(risk?.summary);
  const externalStatus = firstText(
    decision?.external_api_submission_approval_status,
    record(decision?.external_api_submission_approval)?.status,
  );
  const riskActions = Array.isArray(risk?.required_actions)
    ? risk.required_actions.map(text).filter((item): item is string => item !== null)
    : [];
  const triggeredRules = triggered.map((item) => {
    const ruleId = firstText(item.rule_id) ?? "UNKNOWN_RULE";
    const message = firstText(item.message);
    const observed = firstText(item.observed_value);
    return {
      ruleId,
      status: firstText(item.status) ?? "TRIGGERED",
      description: message
        ?? (observed ? `Giá trị quan sát: ${observed}` : `Rule ${ruleId} bị vi phạm`),
    };
  });
  const riskReasons = triggeredRules.map((item) => item.description);
  const reasons = Array.isArray(decision?.reasons)
    ? decision.reasons.map(text).filter((item): item is string => item !== null)
    : [];
  const requiredActionSafeguards = records(decision?.required_actions).map((entry) => {
    const action = firstText(entry.action);
    const owner = firstText(entry.owner);
    return action ? [action, owner ? `Phụ trách: ${owner}` : ""].filter(Boolean).join(" · ") : null;
  }).filter((item): item is string => item !== null);
  const humanConfirmationSafeguards = (Array.isArray(decision?.human_confirmation_points) ? decision.human_confirmation_points : [])
    .map((entry) => text(entry))
    .filter((item): item is string => item !== null)
    .map((entry) => `Cần xác nhận: ${entry}`);
  const safeguards = [
    firstText(decision?.protective_condition),
    ...requiredActionSafeguards,
    ...humanConfirmationSafeguards,
  ].filter((item): item is string => item !== null);
  const confidenceScore = firstNumber(finance?.confidence_score);
  const confidence = confidenceScore !== null ? Math.round(confidenceScore * 100) : null;
  const available = Boolean(finance || risk || decision);

  return {
    label,
    contractId,
    available,
    metrics: [
      metric("contract-value", "Giá trị hợp đồng", firstNumber(finance?.contract_value), "currency"),
      metric(
        "gross-margin",
        "Biên lợi nhuận",
        firstNumber(finance?.gross_margin, economics?.expected_gross_margin_rate),
        "percent",
      ),
      metric(
        "closing-cash",
        "Tiền mặt cuối kỳ",
        firstNumber(finance?.projected_closing_cash, finalCash),
        "currency",
      ),
      metric(
        "funding-need",
        "Nhu cầu vốn",
        firstNumber(finance?.requested_amount, funding?.requested_amount, decision?.capital_need),
        "currency",
      ),
    ],
    cashflow,
    risk: {
      available: Boolean(risk),
      level: firstText(risk?.highest_contract_triggered_severity, risk?.overall_risk_level),
      assessmentStatus: firstText(risk?.risk_assessment_status),
      triggeredCount: firstNumber(riskSummary?.total_rules_triggered, triggered.length),
      evaluatedCount: evaluations.length || null,
      humanReviewRequired: (
        boolean(riskSummary?.human_review_required)
        ?? boolean(risk?.manual_evidence_review_required)
        ?? boolean(risk?.triggered_rule_approval_required)
      ),
      actions: riskActions,
      reasons: riskReasons,
      triggeredRules,
    },
    decision: {
      available: Boolean(decision),
      option: firstText(decision?.recommended_option),
      status: firstText(decision?.decision_status),
      protectiveCondition: firstText(decision?.protective_condition),
      reasons,
      productName: firstText(decision?.selected_bank_product_name),
      confidence,
      safeguards,
    },
    humanGate: {
      available: Boolean(decision || approval),
      approvalId: approval?.approvalId ?? null,
      status: approval?.status ?? externalStatus,
      bankPrecheckStatus: firstText(decision?.bank_precheck_status),
      requiresFounderConfirmation: boolean(decision?.requires_founder_confirmation),
      eligibleScore: firstNumber(decision?.eligibility_score, decision?.eligible_score),
      note: firstText(decision?.precheck_note),
      requestType: firstText(decision?.funding_need_type, finance?.funding_need_type),
      requestedAmount: firstNumber(finance?.requested_amount, funding?.requested_amount, decision?.capital_need),
    },
    summary: firstText(finance?.handoff_summary, risk?.handoff_summary),
  };
}

export function formatMetricValue(metric: DashboardMetric): string {
  if (metric.value === null) return "—";
  if (metric.format === "currency") {
    return new Intl.NumberFormat("vi-VN", {
      style: "currency",
      currency: "VND",
      notation: Math.abs(metric.value) >= 1_000_000 ? "compact" : "standard",
      maximumFractionDigits: 1,
    }).format(metric.value);
  }
  if (metric.format === "percent") {
    return new Intl.NumberFormat("vi-VN", {
      style: "percent",
      maximumFractionDigits: 1,
    }).format(metric.value);
  }
  return new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 1 }).format(metric.value);
}

export function metricDelta(before: DashboardMetric, after: DashboardMetric): number | null {
  if (before.format !== after.format || before.value === null || after.value === null) return null;
  return after.value - before.value;
}

export function deterministicComparisonSummary(
  before: ScenarioDashboardModel,
  after: ScenarioDashboardModel,
  changes: CrisisChangeAudit[],
): string {
  const parts = [`Scenario ghi nhận ${changes.length} thay đổi có audit.`];
  if (before.risk.level || after.risk.level) {
    parts.push(`Rủi ro: ${before.risk.level ?? "—"} → ${after.risk.level ?? "—"}.`);
  }
  if (before.decision.option || after.decision.option) {
    parts.push(`Quyết định: ${before.decision.option ?? "—"} → ${after.decision.option ?? "—"}.`);
  }
  return parts.join(" ");
}
