import type {
  CalculationGraphNode,
  GraphHighlight,
  GraphHighlightMatcher,
  RiskRuleStatus,
} from "@/lib/graph-types";

export type FormulaDefinition = {
  kind: "calculation" | "aggregate";
  label: string;
  expression: string;
  shortExpression: string;
};

export const FORMULA_META: Record<string, FormulaDefinition> = {
  SUM_ORDER_REVENUE: {
    kind: "aggregate",
    label: "Tổng doanh thu đơn hàng phân bổ",
    expression: "Σ Doanh thu các đơn hàng thuộc hợp đồng",
    shortExpression: "Tổng hợp từ TeamPack",
  },
  SUM_ORDER_ESTIMATED_COST: {
    kind: "aggregate",
    label: "Tổng chi phí ước tính đơn hàng",
    expression: "Σ Chi phí ước tính của các đơn hàng thuộc hợp đồng",
    shortExpression: "Tổng hợp từ TeamPack",
  },
  EXPECTED_GROSS_MARGIN_AMOUNT: {
    kind: "calculation",
    label: "Lợi nhuận gộp kỳ vọng",
    expression: "Giá trị hợp đồng × Tỷ lệ lợi nhuận gộp kỳ vọng",
    shortExpression: "Giá trị HĐ × Biên LN",
  },
  ALLOCATED_MARGIN_AMOUNT: {
    kind: "calculation",
    label: "Lợi nhuận đơn hàng phân bổ",
    expression: "Doanh thu đơn hàng phân bổ − Chi phí đơn hàng phân bổ",
    shortExpression: "Doanh thu − Chi phí",
  },
  ALLOCATED_MARGIN_RATE: {
    kind: "calculation",
    label: "Tỷ lệ lợi nhuận đơn hàng phân bổ",
    expression:
      "(Doanh thu đơn hàng phân bổ − Chi phí đơn hàng phân bổ) ÷ Doanh thu đơn hàng phân bổ",
    shortExpression: "(Doanh thu − Chi phí) ÷ Doanh thu",
  },
  ALLOCATED_ORDER_RATIO: {
    kind: "calculation",
    label: "Tỷ lệ giá trị đã phân bổ",
    expression: "Doanh thu đơn hàng phân bổ ÷ Giá trị hợp đồng",
    shortExpression: "Doanh thu phân bổ ÷ Giá trị HĐ",
  },
  UNALLOCATED_CONTRACT_VALUE: {
    kind: "calculation",
    label: "Giá trị hợp đồng chưa phân bổ",
    expression: "Giá trị hợp đồng − Doanh thu đơn hàng phân bổ",
    shortExpression: "Giá trị HĐ − Doanh thu phân bổ",
  },
};

export function formulaDefinition(
  formulaId: string | null,
): FormulaDefinition | null {
  return formulaId ? FORMULA_META[formulaId] || null : null;
}

export const RISK_STATUS_META: Record<
  RiskRuleStatus,
  { label: string; color: string; stroke: string }
> = {
  TRIGGERED: {
    label: "Kích hoạt",
    color: "#fb7185",
    stroke: "#fecdd3",
  },
  NOT_TRIGGERED: {
    label: "Không kích hoạt",
    color: "#22c55e",
    stroke: "#bbf7d0",
  },
  NOT_APPLICABLE: {
    label: "Không áp dụng",
    color: "#86efac",
    stroke: "#dcfce7",
  },
  INSUFFICIENT_EVIDENCE: {
    label: "Thiếu bằng chứng",
    color: "#fbbf24",
    stroke: "#fef3c7",
  },
  RULE_CONFIGURATION_ERROR: {
    label: "Lỗi cấu hình",
    color: "#c084fc",
    stroke: "#e9d5ff",
  },
  RULE_INACTIVE: {
    label: "Không hoạt động",
    color: "#94a3b8",
    stroke: "#e2e8f0",
  },
};

export function structuredNodeValue(
  node: CalculationGraphNode,
): Record<string, unknown> | null {
  return node.value &&
    typeof node.value === "object" &&
    !Array.isArray(node.value)
    ? (node.value as Record<string, unknown>)
    : null;
}

export function riskRuleStatus(
  node: CalculationGraphNode,
): RiskRuleStatus | null {
  if (node.type !== "RISK_RULE") return null;
  const status = String(structuredNodeValue(node)?.status || "").toUpperCase();
  return status in RISK_STATUS_META ? (status as RiskRuleStatus) : null;
}

export function graphNodeCaption(node: CalculationGraphNode): string {
  const status = riskRuleStatus(node);
  if (!status) return node.displayLabel;
  return `${node.canonicalKey} · ${RISK_STATUS_META[status].label}`;
}

export const HIGHLIGHT_COLOR = "#fbbf24";

function matchesMatcher(
  node: CalculationGraphNode,
  matcher: GraphHighlightMatcher,
): boolean {
  if (matcher.canonicalKeys && !matcher.canonicalKeys.includes(node.canonicalKey)) {
    return false;
  }
  if (
    matcher.canonicalKeyPrefix &&
    !node.canonicalKey.startsWith(matcher.canonicalKeyPrefix)
  ) {
    return false;
  }
  if (
    matcher.canonicalKeySuffix &&
    !node.canonicalKey.endsWith(matcher.canonicalKeySuffix)
  ) {
    return false;
  }
  if (matcher.nodeTypes && !matcher.nodeTypes.includes(node.type)) {
    return false;
  }
  return true;
}

export function nodeMatchesHighlight(
  node: CalculationGraphNode,
  highlight: GraphHighlight,
): boolean {
  return highlight.matchers.some((matcher) => matchesMatcher(node, matcher));
}

/**
 * Index highlights by the nodes they land on. Highlights that resolve to no
 * visible node stay out of the map on purpose — the caller reports those
 * separately instead of pretending the change touches nothing.
 */
export function highlightsByNodeId(
  nodes: CalculationGraphNode[],
  highlights: GraphHighlight[],
): Map<string, GraphHighlight[]> {
  const index = new Map<string, GraphHighlight[]>();
  if (highlights.length === 0) return index;
  for (const node of nodes) {
    const matched = highlights.filter((highlight) =>
      nodeMatchesHighlight(node, highlight),
    );
    if (matched.length > 0) index.set(node.id, matched);
  }
  return index;
}
