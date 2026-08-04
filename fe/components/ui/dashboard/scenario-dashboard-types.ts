export type DashboardViewMode = "before" | "after" | "compare";

export type JsonRecord = Record<string, unknown>;

export type PackSet = {
  finance_pack?: JsonRecord | null;
  risk_pack?: JsonRecord | null;
  decision_pack?: JsonRecord | null;
};

export type RunPackResponse = PackSet & {
  session_id: number;
  found?: boolean;
  status?: string;
};

export type CrisisScenarioSummary = {
  scenario_id: string;
  baseline_session_id: number;
  graph_id?: string;
  status?: string;
  created_at?: string;
};

export type CrisisChangeAudit = {
  audit_id?: number;
  scenario_id?: string;
  contract_id?: string;
  crisis_field?: string;
  business_field?: string;
  target_table?: string;
  target_record_id?: string;
  target_column?: string;
  operation?: string;
  unit?: string;
  requested_value?: unknown;
  before_value?: unknown;
  after_value?: unknown;
  source_text?: string;
  execution_status?: string;
};

/** The exact bank precheck a state would need, derived from its Decision and
 *  Finance packs. `funding_need_type` selects the tool *and* its arguments, so
 *  a Crisis Card that moves payment terms produces a different bank call. */
export type ApprovalSpec = {
  tool: string | null;
  arguments: Record<string, unknown> | null;
  funding_need_type: string | null;
  bank_product_id: string | null;
  bank_product_name: string | null;
  capital_need: number | null;
};

export type ApprovalChange = {
  method_changed: boolean;
  before: ApprovalSpec | null;
  after: ApprovalSpec | null;
};

export type ScenarioComparisonResponse = {
  scenario_id: string;
  baseline_session_id: number;
  status?: string;
  before: PackSet;
  after: PackSet;
  changes?: CrisisChangeAudit[];
  downstream?: JsonRecord | null;
  approval_change?: ApprovalChange | null;
};

export type CashflowPoint = {
  month: string;
  projectedClosingCash: number | null;
  cashReserveMinimum: number | null;
  expectedCashIn: number | null;
  expectedCashOut: number | null;
};

export type DashboardMetric = {
  key: string;
  label: string;
  value: number | null;
  format: "currency" | "percent" | "number";
};

export type RiskRuleDetail = {
  /** CONTRACT means the rule fired on this contract's own evidence. */
  scope: "CONTRACT" | "PORTFOLIO";
  severity: string | null;
  ruleId: string;
  status: string;
  description: string;
};

/**
 * A fact the workbook does not record, which the run had to assume to produce a
 * number at all. The exam asks the Decision Card to state the limits of its
 * recommendation, and these are those limits.
 */
export type AssumptionDetail = {
  id: string;
  statement: string;
  basis: string;
  affects: string[];
  sourceSheets: string[];
};

export type RuleRequiredAction = {
  ruleId: string;
  scope: "CONTRACT" | "PORTFOLIO";
  /** Verbatim from 13_RISK_RULES; the panel translates for display only. */
  action: string;
  severity: string | null;
};

export type RiskViewModel = {
  available: boolean;
  level: string | null;
  assessmentStatus: string | null;
  triggeredCount: number | null;
  evaluatedCount: number | null;
  humanReviewRequired: boolean | null;
  actions: string[];
  /** Each triggered rule with the action 13_RISK_RULES attaches to it. */
  ruleActions: RuleRequiredAction[];
  reasons: string[];
  triggeredRules: RiskRuleDetail[];
  /**
   * Contract-scope rules that could not be decided, kept apart from
   * `triggeredRules` so an open question never raises the severity gauge or the
   * triggered count. The Decision card cites these rules in its protective
   * condition, so the rule table has to list them or the two disagree.
   */
  evidenceGapRules: RiskRuleDetail[];
  /** Only the assumptions this run actually leaned on, never a fixed catalogue. */
  assumptions: AssumptionDetail[];
  /** Severity of rules that fired on this contract's own evidence. */
  contractLevel: string | null;
  contractTriggeredCount: number;
  /** Company-wide severity this contract inherits but did not cause. */
  portfolioLevel: string | null;
  portfolioTriggeredCount: number;
};

export type DecisionViewModel = {
  available: boolean;
  option: string | null;
  status: string | null;
  protectiveCondition: string | null;
  reasons: string[];
  productName: string | null;
  confidence: number | null;
  safeguards: string[];
};

export type HumanGateViewModel = {
  available: boolean;
  approvalId: string | null;
  status: string | null;
  bankPrecheckStatus: string | null;
  requiresFounderConfirmation: boolean | null;
  eligibleScore: number | null;
  note: string | null;
  requestType: string | null;
  requestedAmount: number | null;
};

export type ScenarioDashboardModel = {
  label: "Before" | "After";
  contractId: string;
  available: boolean;
  metrics: DashboardMetric[];
  cashflow: CashflowPoint[];
  risk: RiskViewModel;
  decision: DecisionViewModel;
  humanGate: HumanGateViewModel;
  summary: string | null;
};

export type ApprovalReference = {
  approvalId: string;
  status?: string;
} | null;
