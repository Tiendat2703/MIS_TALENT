/**
 * View models for the analytics panels, derived from the pipeline context.
 *
 * These panels shipped as a project-budget template with hardcoded figures.
 * Everything here reads the same `public.context` packs the rest of the
 * dashboard uses, so the panels show this portfolio rather than sample data.
 */

import type { JsonRecord, PackSet } from "./scenario-dashboard-types";

function record(value: unknown): JsonRecord | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as JsonRecord)
    : null;
}

function records(value: unknown): JsonRecord[] {
  return Array.isArray(value)
    ? value.map(record).filter((item): item is JsonRecord => item !== null)
    : [];
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function at(source: JsonRecord | null, ...path: string[]): unknown {
  let current: unknown = source;
  for (const key of path) {
    const asRecord = record(current);
    if (!asRecord || !(key in asRecord)) return undefined;
    current = asRecord[key];
  }
  return current;
}

export type MonthlyBudgetPoint = {
  month: string;
  /** Planned outflow the Finance baseline projected for the month. */
  planned: number | null;
  /** Direct cost plus opex, i.e. what the month actually consumes. */
  actual: number | null;
  variance: number | null;
  variancePct: number | null;
};

export type AllocationSlice = {
  key: string;
  label: string;
  value: number;
  tone: "cost" | "margin" | "unallocated";
};

export type RadarAxis = { key: string; label: string; value: number; ratio: number };

export type ContingencyUsage = {
  reserveMinimum: number | null;
  reserveGap: number | null;
  usedRatio: number | null;
  monthsBelowReserve: string[];
  negativeMonths: string[];
  lowestMonth: string | null;
};

export type ScheduleRiskBar = {
  month: string;
  total: number;
  atRisk: number;
  onTrack: number;
  revenue: number;
};

export type SummaryStat = {
  key: string;
  label: string;
  value: number | null;
  format: "currency" | "percent" | "number";
  hint?: string;
};

export type OverviewPhase = {
  key: string;
  label: string;
  progress: number;
  note: string;
  tone: "done" | "active" | "idle" | "risk";
};

export type PredictionInsight = {
  option: string | null;
  status: string | null;
  reviewPriority: string | null;
  eligibility: number | null;
  confidence: number | null;
  fundingType: string | null;
  protectiveCondition: string | null;
};

export type BackingReason = { key: string; text: string; source: string };

export type CategoryDetail = {
  key: string;
  label: string;
  value: number | null;
  share: number | null;
  note: string;
};

export type DashboardInsights = {
  available: boolean;
  selectedBankProductId: string | null;
  monthlyBudget: MonthlyBudgetPoint[];
  allocation: AllocationSlice[];
  radar: RadarAxis[];
  contingency: ContingencyUsage;
  scheduleRisk: ScheduleRiskBar[];
  summary: SummaryStat[];
  phases: OverviewPhase[];
  prediction: PredictionInsight;
  backing: BackingReason[];
  categories: CategoryDetail[];
};

const CLOSED_ORDER = new Set(["delivered", "completed", "closed", "cancelled"]);
const AT_RISK_ORDER = new Set(["at risk", "delayed", "pending approval", "on hold"]);

function monthOf(value: unknown): string | null {
  const text = str(value);
  return text && text.length >= 7 ? text.slice(0, 7) : null;
}

function findPack(batch: JsonRecord | null, key: string, contractId: string): JsonRecord | null {
  const items = records(batch?.[key]);
  return items.find((item) => str(item.contract_id) === contractId) ?? items[0] ?? null;
}

function buildMonthlyBudget(cashflow: JsonRecord[]): MonthlyBudgetPoint[] {
  return cashflow.map((row) => {
    const planned = num(row.expected_cash_out);
    const direct = num(row.direct_cost);
    const opex = num(row.opex);
    const actual = direct === null && opex === null ? null : (direct ?? 0) + (opex ?? 0);
    const variance = planned !== null && actual !== null ? actual - planned : null;
    return {
      month: monthOf(row.month) ?? "—",
      planned,
      actual,
      variance,
      variancePct: variance !== null && planned ? variance / planned : null,
    };
  });
}

function buildAllocation(allocation: JsonRecord | null): AllocationSlice[] {
  const cost = num(allocation?.allocated_order_cost);
  const margin = num(allocation?.allocated_order_margin_amount);
  const unallocated = num(allocation?.unallocated_contract_value);
  return [
    { key: "cost", label: "Chi phí đơn hàng", value: cost ?? 0, tone: "cost" as const },
    { key: "margin", label: "Lợi nhuận gộp", value: margin ?? 0, tone: "margin" as const },
    { key: "unallocated", label: "Chưa phân bổ", value: unallocated ?? 0, tone: "unallocated" as const },
  ].filter((slice) => slice.value > 0);
}

/** Cash-structure radar: each axis is a cashflow line summed across months. */
function buildRadar(cashflow: JsonRecord[]): RadarAxis[] {
  const total = (key: string) =>
    cashflow.reduce((sum, row) => sum + (num(row[key]) ?? 0), 0);
  const axes = [
    { key: "expected_cash_in", label: "Tiền vào" },
    { key: "expected_cash_out", label: "Tiền ra" },
    { key: "direct_cost", label: "Chi phí trực tiếp" },
    { key: "opex", label: "Chi phí vận hành" },
    { key: "cash_reserve_minimum", label: "Dự trữ tối thiểu" },
  ].map((axis) => ({ ...axis, value: total(axis.key) }));
  const peak = Math.max(...axes.map((axis) => axis.value), 1);
  return axes.map((axis) => ({ ...axis, ratio: axis.value / peak }));
}

function buildContingency(portfolio: JsonRecord | null): ContingencyUsage {
  const reserveMinimum = num(portfolio?.cash_reserve_minimum);
  const reserveGap = num(portfolio?.reserve_gap);
  return {
    reserveMinimum,
    reserveGap,
    usedRatio:
      reserveGap !== null && reserveMinimum
        ? Math.min(reserveGap / reserveMinimum, 2)
        : null,
    monthsBelowReserve: (Array.isArray(portfolio?.months_below_reserve)
      ? portfolio.months_below_reserve
      : []
    ).map(str).filter((item): item is string => item !== null),
    negativeMonths: (Array.isArray(portfolio?.negative_cash_months)
      ? portfolio.negative_cash_months
      : Array.isArray(portfolio?.months_negative_cash)
        ? portfolio.months_negative_cash
        : []
    ).map(str).filter((item): item is string => item !== null),
    lowestMonth: str(portfolio?.lowest_liquidity_month),
  };
}

function buildScheduleRisk(orders: JsonRecord[]): ScheduleRiskBar[] {
  const byMonth = new Map<string, ScheduleRiskBar>();
  for (const order of orders) {
    const month = monthOf(order.due_date);
    if (!month) continue;
    const bucket = byMonth.get(month) ?? {
      month,
      total: 0,
      atRisk: 0,
      onTrack: 0,
      revenue: 0,
    };
    const status = (str(order.status) ?? "").toLowerCase();
    bucket.total += 1;
    bucket.revenue += num(order.order_revenue) ?? 0;
    if (AT_RISK_ORDER.has(status)) bucket.atRisk += 1;
    else bucket.onTrack += 1;
    byMonth.set(month, bucket);
  }
  return [...byMonth.values()].sort((left, right) => left.month.localeCompare(right.month));
}

function buildPhases(contract: JsonRecord | null, orders: JsonRecord[]): OverviewPhase[] {
  const closed = orders.filter((order) =>
    CLOSED_ORDER.has((str(order.status) ?? "").toLowerCase()),
  ).length;
  const atRisk = orders.filter((order) =>
    AT_RISK_ORDER.has((str(order.status) ?? "").toLowerCase()),
  ).length;
  const delivery = orders.length ? Math.round((closed / orders.length) * 100) : 0;
  const status = (str(contract?.status) ?? "").toLowerCase();
  return [
    {
      key: "contract",
      label: "Hợp đồng",
      progress: status === "active" ? 100 : status === "negotiation" ? 45 : 20,
      note: str(contract?.status) ?? "Chưa xác định",
      tone: status === "active" ? "done" : "active",
    },
    {
      key: "delivery",
      label: "Giao hàng",
      progress: delivery,
      note: `${closed}/${orders.length} đơn đã đóng`,
      tone: delivery === 100 ? "done" : delivery > 0 ? "active" : "idle",
    },
    {
      key: "risk",
      label: "Đơn cần theo dõi",
      progress: orders.length ? Math.round((atRisk / orders.length) * 100) : 0,
      note: `${atRisk} đơn ở trạng thái rủi ro`,
      tone: atRisk ? "risk" : "done",
    },
  ];
}

function buildCategories(
  cashflow: JsonRecord[],
  invoiceClassification: JsonRecord | null,
): CategoryDetail[] {
  const totalOut = cashflow.reduce((sum, row) => sum + (num(row.expected_cash_out) ?? 0), 0);
  const direct = cashflow.reduce((sum, row) => sum + (num(row.direct_cost) ?? 0), 0);
  const opex = cashflow.reduce((sum, row) => sum + (num(row.opex) ?? 0), 0);
  const rows: CategoryDetail[] = [
    { key: "direct", label: "Chi phí trực tiếp", value: direct, share: totalOut ? direct / totalOut : null, note: "Tổng theo 6 tháng dự báo" },
    { key: "opex", label: "Chi phí vận hành", value: opex, share: totalOut ? opex / totalOut : null, note: "Tổng theo 6 tháng dự báo" },
  ];
  const invoiceRows: Array<[string, string]> = [
    ["paid_total", "Hóa đơn đã thu"],
    ["open_current_total", "Hóa đơn còn hạn"],
    ["overdue_total", "Hóa đơn quá hạn"],
    ["not_issued_total", "Chưa phát hành"],
  ];
  const invoiceTotal = invoiceRows.reduce(
    (sum, [key]) => sum + (num(invoiceClassification?.[key]) ?? 0),
    0,
  );
  for (const [key, label] of invoiceRows) {
    const value = num(invoiceClassification?.[key]);
    if (value === null) continue;
    rows.push({
      key,
      label,
      value,
      share: invoiceTotal ? value / invoiceTotal : null,
      note: "Phân loại hóa đơn từ Finance",
    });
  }
  return rows;
}

export function buildDashboardInsights({
  packs,
  contractId,
}: {
  packs: PackSet | null;
  contractId: string;
}): DashboardInsights {
  const financeBatch = record(packs?.finance_pack);
  const decisionBatch = record(packs?.decision_pack);
  const finance = findPack(financeBatch, "packs", contractId);
  const decision = findPack(decisionBatch, "decisions", contractId);
  const details = record(finance?.finance_details);
  const allocation = record(details?.order_allocation);
  const portfolio = record(details?.portfolio_context);
  const economics = record(details?.contract_economics);
  const margin = record(details?.contract_margin);

  const cashflow = records(at(financeBatch, "baseline_inputs", "cashflow"));
  const allOrders = records(at(financeBatch, "baseline_inputs", "orders"));
  // Delivery phases are about this contract; the schedule-risk chart is a
  // portfolio view, so one contract would leave it with a single bar.
  const orders = allOrders.filter(
    (order) => !contractId || str(order.contract_id) === contractId,
  );
  const contract = records(at(financeBatch, "baseline_inputs", "contracts"))
    .find((row) => str(row.contract_id) === contractId) ?? null;
  const invoiceClassification = record(
    at(financeBatch, "portfolio_analysis", "invoice_classification"),
  );

  const reasons = (Array.isArray(decision?.reasons) ? decision.reasons : [])
    .map(str)
    .filter((item): item is string => item !== null)
    .map((text, index) => ({ key: `reason-${index}`, text, source: "Decision Agent" }));
  const requiredActions = records(decision?.required_actions)
    .map((entry, index) => {
      const action = str(entry.action);
      return action
        ? { key: `action-${index}`, text: action, source: str(entry.owner) ?? "Hành động yêu cầu" }
        : null;
    })
    .filter((item): item is BackingReason => item !== null);

  const confidence = num(finance?.confidence_score);

  return {
    available: Boolean(finance || decision),
    selectedBankProductId: str(decision?.selected_bank_product_id),
    monthlyBudget: buildMonthlyBudget(cashflow),
    allocation: buildAllocation(allocation),
    radar: buildRadar(cashflow),
    contingency: buildContingency(portfolio),
    scheduleRisk: buildScheduleRisk(allOrders),
    summary: [
      { key: "contract-value", label: "Giá trị hợp đồng", value: num(finance?.contract_value) ?? num(economics?.contract_value), format: "currency" },
      { key: "allocated-cost", label: "Chi phí đã phân bổ", value: num(allocation?.allocated_order_cost), format: "currency" },
      { key: "margin-amount", label: "Lợi nhuận gộp", value: num(margin?.margin_amount) ?? num(allocation?.allocated_order_margin_amount), format: "currency" },
      { key: "margin-pct", label: "Biên lợi nhuận", value: num(margin?.margin_pct) ?? num(allocation?.allocated_order_margin_rate), format: "percent" },
      { key: "funding-need", label: "Nhu cầu vốn", value: num(portfolio?.funding_need), format: "currency" },
      { key: "closing-cash", label: "Tiền mặt cuối kỳ", value: num(portfolio?.projected_closing_cash), format: "currency" },
    ],
    phases: buildPhases(contract, orders),
    prediction: {
      option: str(decision?.recommended_option),
      status: str(decision?.decision_status),
      reviewPriority: str(decision?.review_priority),
      eligibility: num(decision?.eligibility_score),
      confidence: confidence === null ? null : Math.round(confidence * 100),
      fundingType: str(decision?.funding_need_type),
      protectiveCondition: str(decision?.protective_condition),
    },
    backing: [...reasons, ...requiredActions],
    categories: buildCategories(cashflow, invoiceClassification),
  };
}
