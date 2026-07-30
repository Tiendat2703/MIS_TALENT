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
