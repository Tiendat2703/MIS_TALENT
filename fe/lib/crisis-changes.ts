import type {
  GraphHighlight,
  GraphHighlightMatcher,
} from "@/lib/graph-types";

export type PaymentScheduleItem = {
  label: string;
  percentage: number;
  due_date: string | null;
  due_rule: string | null;
};

export type CrisisChange = {
  change_id: string;
  category: "deadline" | "cost" | "payment" | "finance_condition" | "scope";
  operation: string;
  value: string | number;
  unit: string;
  scope: string;
  target_record_ids: string[];
  target_path: string | null;
  target_field: string | null;
  before_value: string | number | null;
  payment_schedule: PaymentScheduleItem[];
  source_text: string;
  confidence: number;
};

export type AffectedField = {
  path: string;
  label: string;
};

export const CATEGORY_LABELS: Record<CrisisChange["category"], string> = {
  deadline: "Thời hạn",
  cost: "Chi phí",
  payment: "Thanh toán",
  finance_condition: "Điều kiện tài trợ",
  scope: "Phạm vi",
};

export const CRISIS_TEMPLATE_METADATA: Record<CrisisChange["category"], {
  affectedAgent: string;
  dashboardUpdate: string;
  teamAction: string;
}> = {
  deadline: {
    affectedAgent: "Risk & Compliance Agent",
    dashboardUpdate: "Delivery risk, penalty exposure",
    teamAction: "Recalculate risk and approval condition",
  },
  cost: {
    affectedAgent: "Data & Finance Agent",
    dashboardUpdate: "Funding gap, gross margin",
    teamAction: "Recalculate cashflow and margin",
  },
  payment: {
    affectedAgent: "Data & Finance Agent",
    dashboardUpdate: "Projected closing cash",
    teamAction: "Update cashflow scenario",
  },
  finance_condition: {
    affectedAgent: "Decision & Partner Agent",
    dashboardUpdate: "Recommended partner/option",
    teamAction: "Re-rank options and Decision Card",
  },
  scope: {
    affectedAgent: "All core agents",
    dashboardUpdate: "Risk level and final decision",
    teamAction: "Create before/after decision diff",
  },
};

export const OPERATION_LABELS: Record<string, string> = {
  SET: "Đặt thành",
  INCREASE_BY: "Tăng thêm",
  DECREASE_BY: "Giảm đi",
  DELAY_BY: "Lùi",
  ADVANCE_BY: "Đẩy sớm",
  REPLACE_SCHEDULE: "Thay lịch",
};

export const SCOPE_LABELS: Record<string, string> = {
  CONTRACT: "Toàn hợp đồng",
  REMAINING_ORDERS: "Các đơn hàng còn lại",
  SPECIFIC_ORDERS: "Đơn hàng cụ thể",
  SPECIFIC_CASHFLOW_MONTHS: "Tháng dòng tiền cụ thể",
  UNPAID_INVOICES: "Hóa đơn chưa thanh toán",
  SPECIFIC_INVOICES: "Hóa đơn cụ thể",
  BANK_PRODUCT: "Sản phẩm ngân hàng",
  CREDIT_PROFILE: "Hồ sơ tín dụng",
};

export const UNIT_LABELS: Record<string, string> = {
  DAYS: "ngày",
  DATE: "",
  VND: "VND",
  PERCENT: "%",
  PERCENTAGE_POINTS: "điểm phần trăm",
  SCHEDULE: "",
  MONTHS: "tháng",
  TEXT: "",
  QUANTITY: "",
};

export const CONDITION_FIELD_LABELS: Record<string, string> = {
  collateral_ratio: "Tỷ lệ tài sản bảo đảm",
  annual_rate_or_fee: "Lãi suất hoặc phí năm",
  processing_fee_rate: "Phí xử lý",
  minimum_amount: "Hạn mức tối thiểu",
  requested_amount: "Số tiền đề nghị cấp vốn",
  tenor: "Kỳ hạn cấp vốn",
  eligibility_score: "Điểm đủ điều kiện",
  collateral_or_basis: "Cơ sở bảo đảm",
};

export function getAffectedFields(change: CrisisChange): AffectedField[] {
  if (change.target_path) {
    const labels: Record<string, string> = {
      "contract.end_date": "Ngày kết thúc hợp đồng",
      "orders.due_date": "Ngày đến hạn của đơn hàng",
      "orders.estimated_cost": "Chi phí ước tính của đơn hàng",
      "cashflow.direct_cost": "Chi phí trực tiếp theo tháng",
      "contract.payment_terms": "Điều khoản/lịch thanh toán",
      "invoice.due_date": "Ngày đến hạn hóa đơn",
      "bank_product.annual_rate_or_fee": "Lãi suất hoặc phí năm",
      "bank_product.processing_fee_rate": "Phí xử lý",
      "bank_product.collateral_ratio": "Tỷ lệ tài sản bảo đảm",
      "credit_profile.collateral_or_basis": "Cơ sở bảo đảm",
      "scope.number_of_provinces": "Số tỉnh trong phạm vi",
      "scope.number_of_orders": "Số đơn hàng trong phạm vi",
    };
    return [{
      path: change.target_path,
      label: labels[change.target_path] ?? change.target_path,
    }];
  }
  switch (change.category) {
    case "deadline":
      return change.scope === "CONTRACT"
        ? [{ path: "contract.end_date", label: "Ngày kết thúc hợp đồng" }]
        : [{ path: "orders.due_date", label: "Ngày đến hạn của đơn hàng" }];
    case "cost":
      return [{
        path: "orders.estimated_cost",
        label: "Chi phí ước tính của đơn hàng",
      }];
    case "payment":
      if (change.operation === "REPLACE_SCHEDULE" || change.unit === "SCHEDULE") {
        return [{
          path: "contract.payment_terms",
          label: "Điều khoản và lịch thanh toán",
        }];
      }
      if (change.unit === "DATE" || change.unit === "DAYS") {
        return [{
          path: "invoice.due_date",
          label: "Ngày đến hạn thanh toán hóa đơn",
        }];
      }
      return [{
        path: "invoice.invoice_amount",
        label: "Giá trị phải thanh toán của hóa đơn",
      }];
    case "finance_condition": {
      const field = change.target_field ?? "";
      const source = change.scope === "BANK_PRODUCT"
        ? "bank_product"
        : "credit_profile";
      return [{
        path: `${source}.${field}`,
        label: CONDITION_FIELD_LABELS[field] ?? field,
      }];
    }
    case "scope":
      return [{ path: "scope", label: "Phạm vi hợp đồng" }];
  }
}

export function formatChangeValue(change: CrisisChange): string {
  const value = typeof change.value === "number"
    ? new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 }).format(change.value)
    : change.value;
  const unit = UNIT_LABELS[change.unit] ?? change.unit;
  if (
    change.category === "scope" &&
    change.before_value != null &&
    typeof change.before_value === "number" &&
    typeof change.value === "number" &&
    ["INCREASE_BY", "DECREASE_BY"].includes(change.operation)
  ) {
    const after = change.operation === "INCREASE_BY"
      ? change.before_value + change.value
      : change.before_value - change.value;
    return `${change.before_value} → ${after} (${change.operation === "INCREASE_BY" ? "+" : "-"}${change.value})`;
  }
  if (change.before_value != null) {
    return `${change.before_value} → ${value}${unit === "%" ? unit : unit ? ` ${unit}` : ""}`;
  }
  return `${OPERATION_LABELS[change.operation] ?? change.operation} ${value}${unit === "%" ? unit : ` ${unit}`}`.trim();
}

type ResolvedTarget = {
  matchers: GraphHighlightMatcher[];
  precision: GraphHighlight["precision"];
  note: string;
};

const SCOPE_RESOLVED_LATER =
  "Backend chốt danh sách bản ghi từ baseline khi bạn xác nhận; graph đang tô " +
  "toàn bộ ứng viên của hợp đồng nên có thể rộng hơn kết quả thật.";

/**
 * Finance packs that carry `baseline_inputs` produce one graph node per order,
 * invoice or contract column. Leaner packs only produce the aggregate the
 * column feeds. Every change therefore matches both, so the highlight lands
 * somewhere real whichever shape the graph was built in.
 */
function recordTarget(
  change: CrisisChange,
  entity: "order" | "invoice",
  column: string,
  explicitScope: string,
  aggregateKeys: string[],
  aggregateNote: string,
): ResolvedTarget {
  const ids = change.target_record_ids;
  const aggregate = { canonicalKeys: aggregateKeys };
  if (change.scope === explicitScope && ids.length > 0) {
    return {
      matchers: [
        { canonicalKeys: ids.map((id) => `${entity}:${id}:${column}`) },
        aggregate,
      ],
      precision: "exact",
      note: `Crisis Card nêu đích danh ${ids.length} bản ghi. ${aggregateNote}`,
    };
  }
  return {
    matchers: [
      { canonicalKeyPrefix: `${entity}:`, canonicalKeySuffix: `:${column}` },
      aggregate,
    ],
    precision: "scope",
    note: `${SCOPE_RESOLVED_LATER} ${aggregateNote}`,
  };
}

const ORDER_COST_AGGREGATE =
  "Nếu baseline không lưu từng đơn hàng, thay đổi hiện ở chỉ số tổng " +
  "allocated_order_cost.";
const INVOICE_AGGREGATE =
  "Nếu baseline không lưu từng hóa đơn, thay đổi hiện ở node tổng hợp " +
  "invoice_inputs.";
const DELAY_AGGREGATE =
  "Trễ hạn giao hàng được Risk đọc qua chỉ số delivery_delay_days.";

/**
 * Mirror of `app/service/planner/crisis_adapter.py`: the canonical keys below
 * are the same ones the adapter writes into `FinanceCrisisChange.target_key`,
 * which is what makes the highlight match the change that will actually run.
 */
function resolveTarget(
  change: CrisisChange,
  contractId: string,
): ResolvedTarget | null {
  switch (change.category) {
    case "deadline":
      if (change.scope === "CONTRACT") {
        return {
          matchers: [
            { canonicalKeys: [`contract:${contractId}:end_date`] },
            { canonicalKeys: ["delivery_delay_days"] },
          ],
          precision: "exact",
          note:
            "Ngày kết thúc hợp đồng là mốc Risk dùng để chấm phạt trễ hạn. " +
            DELAY_AGGREGATE,
        };
      }
      return recordTarget(
        change,
        "order",
        "due_date",
        "SPECIFIC_ORDERS",
        ["delivery_delay_days"],
        DELAY_AGGREGATE,
      );

    case "cost":
      if (change.scope === "SPECIFIC_CASHFLOW_MONTHS") {
        const months = change.target_record_ids;
        return {
          matchers: [
            months.length > 0
              ? {
                  canonicalKeys: months.map(
                    (month) => `cashflow:${month}:direct_cost`,
                  ),
                }
              : {
                  canonicalKeyPrefix: "cashflow:",
                  canonicalKeySuffix: ":direct_cost",
                },
          ],
          precision: months.length > 0 ? "exact" : "scope",
          note:
            "Node dòng tiền thuộc phạm vi danh mục, không nằm trong khung " +
            "nhìn theo hợp đồng nên sẽ không tô được ở đây.",
        };
      }
      return recordTarget(
        change,
        "order",
        "estimated_cost",
        "SPECIFIC_ORDERS",
        ["allocated_order_cost"],
        ORDER_COST_AGGREGATE,
      );

    case "payment":
      if (
        change.scope === "CONTRACT" &&
        (change.operation === "REPLACE_SCHEDULE" ||
          change.unit === "SCHEDULE" ||
          change.unit === "TEXT")
      ) {
        return {
          matchers: [
            {
              canonicalKeys: [
                `contract:${contractId}:payment_terms`,
                "payment_terms",
              ],
            },
          ],
          precision: "exact",
          note: "Thay điều khoản thanh toán của hợp đồng.",
        };
      }
      return recordTarget(
        change,
        "invoice",
        "due_date",
        "SPECIFIC_INVOICES",
        ["invoice_inputs"],
        INVOICE_AGGREGATE,
      );

    case "finance_condition": {
      const field = change.target_field ?? "";
      if (field === "requested_amount") {
        return {
          matchers: [
            { canonicalKeys: ["requested_amount", "funding_need_status"] },
          ],
          precision: "exact",
          note:
            "Nhu cầu vốn có node riêng trong graph; baseline chưa chốt số thì " +
            "nằm ở node funding_need_status.",
        };
      }
      if (change.scope === "BANK_PRODUCT") {
        return {
          matchers: [{ nodeTypes: ["BANK_PRODUCT"] }],
          precision: "scope",
          note:
            `Điều kiện "${CONDITION_FIELD_LABELS[field] ?? field}" nằm trong ` +
            "danh mục sản phẩm ngân hàng; graph chỉ lưu sản phẩm đã chọn nên " +
            "tô ở node đó.",
        };
      }
      return {
        matchers: [{ nodeTypes: ["DECISION"] }],
        precision: "scope",
        note:
          `Hồ sơ tín dụng "${CONDITION_FIELD_LABELS[field] ?? field}" không có ` +
          "node riêng; thay đổi rơi vào quyết định cuối.",
      };
    }
    case "scope":
      return null;
  }
}

export function crisisGraphHighlights(
  changes: CrisisChange[],
  contractId: string,
): GraphHighlight[] {
  const highlights: GraphHighlight[] = [];
  for (const change of changes) {
    const target = resolveTarget(change, contractId);
    if (!target) continue;
    highlights.push({
      id: change.change_id,
      title: `${change.change_id} · ${CATEGORY_LABELS[change.category]}`,
      detail: formatChangeValue(change),
      precision: target.precision,
      note: target.note,
      matchers: target.matchers,
    });
  }
  return highlights;
}
