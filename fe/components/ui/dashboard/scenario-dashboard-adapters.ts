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

const RISK_SEVERITY_RANK: Record<string, number> = {
  LOW: 1,
  MEDIUM: 2,
  HIGH: 3,
  CRITICAL: 4,
};

/** Worst severity among the given rules, or null when none carry one. */
function peakSeverity(rules: Array<{ severity: string | null }>): string | null {
  let best: string | null = null;
  for (const rule of rules) {
    const level = rule.severity?.toUpperCase();
    if (!level || !(level in RISK_SEVERITY_RANK)) continue;
    if (!best || RISK_SEVERITY_RANK[level] > RISK_SEVERITY_RANK[best]) best = level;
  }
  return best;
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
  // contract_economics holds the contract's agreed terms, which a Crisis Card
  // never moves. The recalculated figures live in contract_margin and
  // order_allocation, and the liquidity impact in portfolio_context.
  const contractMargin = record(details?.contract_margin);
  const allocation = record(details?.order_allocation);
  const portfolio = record(details?.portfolio_context);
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
  // The pack's flat `required_actions` loses which rule asked for what, yet each
  // evaluation carries its own. Sheet 17 asks a deadline card to recalculate the
  // approval condition, so "who must do what because of which rule" has to be
  // answerable by pointing at one line.
  const ruleActions = triggered
    .map((item) => ({
      ruleId: firstText(item.rule_id) ?? "UNKNOWN_RULE",
      scope: firstText(item.scope)?.toUpperCase() === "PORTFOLIO"
        ? ("PORTFOLIO" as const)
        : ("CONTRACT" as const),
      action: firstText(item.required_action) ?? "",
      severity: firstText(item.severity),
    }))
    .filter((item) => item.action !== "");
  const triggeredRules = triggered.map((item) => {
    const ruleId = firstText(item.rule_id) ?? "UNKNOWN_RULE";
    const message = firstText(item.message);
    const observed = firstText(item.observed_value);
    return {
      // A PORTFOLIO hit is company-wide evidence this contract inherits, not a
      // fault of the contract itself, so the Decision card can separate them.
      scope: firstText(item.scope)?.toUpperCase() === "PORTFOLIO"
        ? ("PORTFOLIO" as const)
        : ("CONTRACT" as const),
      ruleId,
      severity: firstText(item.severity),
      status: firstText(item.status) ?? "TRIGGERED",
      description: message
        ?? (observed ? `Giá trị quan sát: ${observed}` : `Rule ${ruleId} bị vi phạm`),
    };
  });
  const contractRules = triggeredRules.filter((rule) => rule.scope === "CONTRACT");
  const portfolioRules = triggeredRules.filter((rule) => rule.scope === "PORTFOLIO");
  // A rule the run could not decide is an open question, not a verdict. It stays
  // out of `triggeredRules` so severity, counts and reasons keep meaning "what
  // actually fired", and is surfaced separately. NOT_APPLICABLE is excluded on
  // purpose: that answer is settled and leaves nothing for a human to do.
  const evidenceGapRules = evaluations
    .filter((item) => {
      const status = text(item.status);
      return (
        (status === "INSUFFICIENT_EVIDENCE" || status === "RULE_CONFIGURATION_ERROR")
        && firstText(item.scope)?.toUpperCase() !== "PORTFOLIO"
      );
    })
    .map((item) => {
      const ruleId = firstText(item.rule_id) ?? "UNKNOWN_RULE";
      const missing = (Array.isArray(item.missing_fields) ? item.missing_fields : [])
        .map((entry) => text(entry))
        .filter((entry): entry is string => entry !== null)
        .join(", ");
      return {
        scope: "CONTRACT" as const,
        ruleId,
        severity: firstText(item.severity),
        status: firstText(item.status) ?? "INSUFFICIENT_EVIDENCE",
        description: firstText(item.message)
          ?? (missing
            ? `Thiếu dữ liệu: ${missing}`
            : `Rule ${ruleId} chưa đủ bằng chứng để kết luận`),
      };
    });
  const riskReasons = triggeredRules.map((item) => item.description);
  const assumptions = records(risk?.assumptions)
    .map((item) => ({
      id: firstText(item.assumption_id) ?? "",
      statement: firstText(item.statement) ?? "",
      basis: firstText(item.basis) ?? "",
      affects: (Array.isArray(item.affects) ? item.affects : [])
        .map((entry) => text(entry))
        .filter((entry): entry is string => entry !== null),
      sourceSheets: (Array.isArray(item.source_sheets) ? item.source_sheets : [])
        .map((entry) => text(entry))
        .filter((entry): entry is string => entry !== null),
    }))
    .filter((item) => item.id !== "" && item.statement !== "");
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
        firstNumber(
          contractMargin?.margin_pct,
          allocation?.allocated_order_margin_rate,
          finance?.gross_margin,
          economics?.expected_gross_margin_rate,
        ),
        "percent",
      ),
      metric(
        "margin-amount",
        "Lợi nhuận gộp",
        firstNumber(
          contractMargin?.margin_amount,
          allocation?.allocated_order_margin_amount,
          economics?.expected_gross_margin_amount,
        ),
        "currency",
      ),
      metric(
        "closing-cash",
        "Tiền mặt cuối kỳ",
        firstNumber(finance?.projected_closing_cash, finalCash),
        "currency",
      ),
      metric(
        "reserve-gap",
        "Thiếu hụt dự trữ",
        firstNumber(portfolio?.reserve_gap, portfolio?.maximum_reserve_gap),
        "currency",
      ),
      metric(
        "funding-need",
        "Nhu cầu vốn Finance",
        firstNumber(portfolio?.funding_need),
        "currency",
      ),
      metric(
        "requested-amount",
        "Số tiền đề nghị",
        firstNumber(finance?.requested_amount, funding?.requested_amount, decision?.capital_need),
        "currency",
      ),
    ],
    cashflow,
    risk: {
      available: Boolean(risk),
      // Overall severity first. The contract-scope field only covers rules that
      // fired on this contract, so a Medium there would otherwise mask a High
      // the portfolio raised. Real packs leave the top-level fields null and
      // carry the value in summary.highest_severity, hence the summary here.
      level: firstText(
        riskSummary?.highest_severity,
        risk?.overall_risk_level,
        risk?.highest_portfolio_triggered_severity,
        risk?.highest_contract_triggered_severity,
      ),
      assessmentStatus: firstText(risk?.risk_assessment_status),
      triggeredCount: firstNumber(riskSummary?.total_rules_triggered, triggered.length),
      evaluatedCount: evaluations.length || null,
      humanReviewRequired: (
        boolean(riskSummary?.human_review_required)
        ?? boolean(risk?.manual_evidence_review_required)
        ?? boolean(risk?.triggered_rule_approval_required)
      ),
      actions: riskActions,
      ruleActions,
      reasons: riskReasons,
      triggeredRules,
      evidenceGapRules,
      assumptions,
      // Scope-split severity: the gauge answers "how risky is this contract",
      // which a company-wide hit it merely inherits must not decide.
      contractLevel: firstText(
        risk?.highest_contract_triggered_severity,
        peakSeverity(contractRules),
      ),
      contractTriggeredCount: contractRules.length,
      portfolioLevel: firstText(
        risk?.highest_portfolio_triggered_severity,
        peakSeverity(portfolioRules),
      ),
      portfolioTriggeredCount: portfolioRules.length,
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
