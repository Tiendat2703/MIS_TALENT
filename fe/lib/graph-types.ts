export type CalculationNodeType =
  | "CONTRACT"
  | "INPUT"
  | "METRIC"
  | "EVIDENCE"
  | "RISK_RULE"
  | "BANK_PRODUCT"
  | "DECISION"
  | "PORTFOLIO";

export type CalculationRelationType =
  | "BELONGS_TO"
  | "HAS_INPUT"
  | "HAS_METRIC"
  | "INPUT_TO"
  | "EVALUATED_BY"
  | "EXPLAINS"
  | "MATCHES_PRODUCT"
  | "INFORMS"
  | "HAS_DECISION";

export type RiskRuleStatus =
  | "TRIGGERED"
  | "NOT_TRIGGERED"
  | "NOT_APPLICABLE"
  | "INSUFFICIENT_EVIDENCE"
  | "RULE_CONFIGURATION_ERROR"
  | "RULE_INACTIVE";

export type GraphViewPreset = "all" | "decision" | "formula";

export type CalculationGraphNode = {
  id: string;
  type: CalculationNodeType;
  labels: string[];
  displayLabel: string;
  displayName: string;
  canonicalKey: string;
  scopeId: string;
  scopeType: string;
  contractId: string | null;
  sourceStage: string | null;
  sourcePath: string | null;
  unit: string | null;
  formulaId: string | null;
  value: unknown;
};

export type CalculationGraphLink = {
  id: string;
  source: string | CalculationGraphNode;
  target: string | CalculationGraphNode;
  type: CalculationRelationType;
  formulaId: string | null;
  sourceStage: string | null;
  sourcePath: string | null;
};

/**
 * One rule for pointing at graph nodes without knowing their ids up front.
 * Every constraint present must hold, so `{canonicalKeyPrefix: "order:",
 * canonicalKeySuffix: ":due_date"}` reads as "every order due date".
 */
export type GraphHighlightMatcher = {
  canonicalKeys?: string[];
  canonicalKeyPrefix?: string;
  canonicalKeySuffix?: string;
  nodeTypes?: CalculationNodeType[];
};

/**
 * An outside-the-graph fact (today: one Crisis Card change) painted onto the
 * nodes it will move. `precision` separates targets the caller resolved to
 * exact records from targets the backend only resolves at confirmation time.
 */
export type GraphHighlight = {
  id: string;
  title: string;
  detail: string;
  precision: "exact" | "scope";
  note: string;
  matchers: GraphHighlightMatcher[];
};

export type CalculationGraphResponse = {
  graph: {
    id: string;
    baselineSessionId: number;
    status: string;
  };
  contracts: Array<{
    id: string;
    label: string;
  }>;
  selectedContractId: string | null;
  nodes: CalculationGraphNode[];
  links: CalculationGraphLink[];
};
