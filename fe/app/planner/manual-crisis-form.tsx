"use client";

import { Check, CircleAlert, LoaderCircle, Plus, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";
import type { CrisisChange, PaymentScheduleItem } from "@/lib/crisis-changes";

type ContractOption = {
  contract_id: string;
  customer_name: string | null;
  description: string | null;
};

type ContractBaseline = {
  contract_id: string;
  description: string | null;
  end_date: string | null;
  payment_terms: string | null;
  orders: Array<{ order_id: string; due_date: string | null; status: string | null; estimated_cost: number | null }>;
  invoices: Array<{ invoice_id: string; due_date: string | null; status: string | null; paid_date: string | null }>;
};

type ManualOptions = {
  contract: ContractOption;
  baseline_session_id: number;
  baseline_hash: string;
  contract_baseline: ContractBaseline;
  cashflow_months: string[];
  cashflow_rows: Array<Record<string, unknown>>;
  bank_products: Array<Record<string, unknown>>;
  credit_profiles: Array<Record<string, unknown>>;
  province_count_suggestion: number | null;
};

export type ManualPlannerOutput = {
  draft_id: string;
  contract_id: string;
  status: "COLLECTING" | "NEEDS_CLARIFICATION" | "READY_FOR_CONFIRMATION" | "CONFIRMED";
  assistant_message: string;
  changes: CrisisChange[];
  missing_fields: string[];
  requires_confirmation: boolean;
  input_source: "PLANNER_AGENT" | "MANUAL_FORM";
};

type ScheduleRow = PaymentScheduleItem & { id: string };
type ChangeForm = {
  id: string;
  category: CrisisChange["category"];
  target_path: string;
  operation: string;
  unit: string;
  scope: string;
  value: string;
  before_value: string;
  baseline_confirmed: boolean;
  target_record_ids: string[];
  source_text: string;
  payment_schedule: ScheduleRow[];
};

type TargetDefinition = {
  path: string;
  label: string;
  operation: string;
  unit: string;
  scope: string;
};

const CATEGORY_LABELS: Record<CrisisChange["category"], string> = {
  deadline: "deadline_change",
  cost: "cost_change",
  payment: "payment_change",
  finance_condition: "finance_condition_change",
  scope: "scope_change",
};

const TARGETS: Record<CrisisChange["category"], TargetDefinition[]> = {
  deadline: [
    { path: "contract.end_date", label: "Ngày kết thúc hợp đồng", operation: "DELAY_BY", unit: "DAYS", scope: "CONTRACT" },
    { path: "orders.due_date", label: "Ngày đến hạn order", operation: "DELAY_BY", unit: "DAYS", scope: "SPECIFIC_ORDERS" },
  ],
  cost: [
    { path: "orders.estimated_cost", label: "Chi phí ước tính order", operation: "INCREASE_BY", unit: "PERCENT", scope: "REMAINING_ORDERS" },
    { path: "cashflow.direct_cost", label: "Chi phí trực tiếp theo tháng", operation: "INCREASE_BY", unit: "PERCENT", scope: "SPECIFIC_CASHFLOW_MONTHS" },
  ],
  payment: [
    { path: "contract.payment_terms", label: "Điều khoản/lịch thanh toán", operation: "REPLACE_SCHEDULE", unit: "TEXT", scope: "CONTRACT" },
    { path: "invoice.due_date", label: "Ngày đến hạn invoice", operation: "DELAY_BY", unit: "DAYS", scope: "UNPAID_INVOICES" },
  ],
  finance_condition: [
    { path: "bank_product.annual_rate_or_fee", label: "Lãi suất hoặc phí năm", operation: "INCREASE_BY", unit: "PERCENTAGE_POINTS", scope: "BANK_PRODUCT" },
    { path: "bank_product.processing_fee_rate", label: "Phí xử lý", operation: "INCREASE_BY", unit: "PERCENTAGE_POINTS", scope: "BANK_PRODUCT" },
    { path: "bank_product.collateral_ratio", label: "Tỷ lệ tài sản bảo đảm", operation: "INCREASE_BY", unit: "PERCENTAGE_POINTS", scope: "BANK_PRODUCT" },
    { path: "credit_profile.collateral_or_basis", label: "Cơ sở bảo đảm tín dụng", operation: "SET", unit: "TEXT", scope: "CREDIT_PROFILE" },
  ],
  scope: [
    { path: "scope.number_of_provinces", label: "Số tỉnh", operation: "SET", unit: "QUANTITY", scope: "CONTRACT" },
    { path: "scope.number_of_orders", label: "Số order", operation: "SET", unit: "QUANTITY", scope: "CONTRACT" },
  ],
};

const inputClass = "h-11 w-full rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] px-3 text-sm outline-none transition focus:border-emerald-500/60";

function newScheduleRow(): ScheduleRow {
  return { id: crypto.randomUUID(), label: "", percentage: 0, due_date: null, due_rule: null };
}

function newChange(category: CrisisChange["category"] = "deadline"): ChangeForm {
  const target = TARGETS[category][0];
  return {
    id: crypto.randomUUID(),
    category,
    target_path: target.path,
    operation: target.operation,
    unit: target.unit,
    scope: target.scope,
    value: "",
    before_value: "",
    baseline_confirmed: false,
    target_record_ids: [],
    source_text: "",
    payment_schedule: [],
  };
}

async function readJson<T>(response: Response): Promise<T> {
  const payload = await response.json().catch(() => ({})) as T & { detail?: string };
  if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`);
  return payload;
}

function numericUnit(unit: string) {
  return ["DAYS", "VND", "PERCENT", "PERCENTAGE_POINTS", "QUANTITY"].includes(unit);
}

type ChangePreview = { before: string; after: string; delta: string };

function displayValue(value: unknown): string {
  if (value == null || value === "") return "—";
  if (typeof value === "number") {
    return new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 }).format(value);
  }
  return String(value);
}

function addDays(value: unknown, days: number): string | null {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const parsed = new Date(`${value}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return null;
  parsed.setUTCDate(parsed.getUTCDate() + days);
  return parsed.toISOString().slice(0, 10);
}

function previewScalar(change: ChangeForm, before: unknown): ChangePreview {
  if (change.payment_schedule.length) {
    const total = change.payment_schedule.reduce((sum, row) => sum + row.percentage, 0);
    return {
      before: displayValue(before),
      after: `${change.payment_schedule.length} đợt · ${displayValue(total)}%`,
      delta: "Thay lịch thanh toán",
    };
  }
  if (!change.value.trim()) return { before: displayValue(before), after: "—", delta: "—" };
  if (change.unit === "DATE") {
    const beforeTime = typeof before === "string" ? Date.parse(`${before}T00:00:00Z`) : Number.NaN;
    const afterTime = Date.parse(`${change.value}T00:00:00Z`);
    const days = Number.isNaN(beforeTime) || Number.isNaN(afterTime)
      ? null
      : Math.round((afterTime - beforeTime) / 86_400_000);
    return { before: displayValue(before), after: change.value, delta: days == null ? "—" : `${days >= 0 ? "+" : ""}${days} ngày` };
  }
  if (change.unit === "DAYS") {
    const amount = Number(change.value);
    const signed = change.operation === "ADVANCE_BY" ? -amount : amount;
    return {
      before: displayValue(before),
      after: displayValue(addDays(before, signed)),
      delta: `${signed >= 0 ? "+" : ""}${signed} ngày`,
    };
  }
  if (numericUnit(change.unit) && change.unit !== "DAYS") {
    const baseline = Number(before);
    const amount = Number(change.value);
    if (!Number.isFinite(baseline) || !Number.isFinite(amount)) {
      return { before: displayValue(before), after: displayValue(change.value), delta: "—" };
    }
    let after = amount;
    if (change.operation === "INCREASE_BY") {
      after = change.unit === "PERCENT" ? baseline * (1 + amount / 100) : baseline + amount;
    } else if (change.operation === "DECREASE_BY") {
      after = change.unit === "PERCENT" ? baseline * (1 - amount / 100) : baseline - amount;
    }
    const delta = after - baseline;
    return {
      before: displayValue(baseline),
      after: displayValue(after),
      delta: `${delta >= 0 ? "+" : ""}${displayValue(delta)}`,
    };
  }
  return { before: displayValue(before), after: change.value, delta: "Thay thế" };
}

function changePreview(change: ChangeForm, options: ManualOptions): ChangePreview {
  const baseline = options.contract_baseline;
  let rows: Array<{ id: string; value: unknown }> = [];
  if (change.target_path === "contract.end_date") rows = [{ id: baseline.contract_id, value: baseline.end_date }];
  if (change.target_path === "contract.payment_terms") rows = [{ id: baseline.contract_id, value: baseline.payment_terms }];
  if (change.target_path.startsWith("orders.")) {
    const selected = change.scope === "REMAINING_ORDERS"
      ? baseline.orders.filter((row) => !["cancelled", "canceled", "completed", "delivered", "closed"].includes((row.status || "").toLowerCase()))
      : baseline.orders.filter((row) => change.target_record_ids.includes(row.order_id));
    const field = change.target_path === "orders.due_date" ? "due_date" : "estimated_cost";
    rows = selected.map((row) => ({ id: row.order_id, value: row[field] }));
  }
  if (change.target_path === "invoice.due_date") {
    const unpaid = baseline.invoices.filter((row) => !row.paid_date && !["paid", "settled", "cancelled", "canceled"].includes((row.status || "").toLowerCase()));
    const selected = change.scope === "UNPAID_INVOICES" ? unpaid : unpaid.filter((row) => change.target_record_ids.includes(row.invoice_id));
    rows = selected.map((row) => ({ id: row.invoice_id, value: row.due_date }));
  }
  if (change.target_path === "cashflow.direct_cost") {
    rows = options.cashflow_rows
      .filter((row) => change.target_record_ids.includes(String(row.month || "")))
      .map((row) => ({ id: String(row.month), value: row.direct_cost }));
  }
  if (change.target_path.startsWith("bank_product.")) {
    const field = change.target_path.split(".")[1];
    rows = options.bank_products
      .filter((row) => change.target_record_ids.includes(String(row.bank_product_id || "")))
      .map((row) => ({ id: String(row.bank_product_id), value: row[field] }));
  }
  if (change.target_path === "credit_profile.collateral_or_basis") {
    rows = options.credit_profiles
      .filter((row) => change.target_record_ids.includes(String(row.credit_case_id || "")))
      .map((row) => ({ id: String(row.credit_case_id), value: row.collateral_or_basis }));
  }
  if (change.target_path.startsWith("scope.")) rows = [{ id: baseline.contract_id, value: change.before_value }];
  if (!rows.length) return { before: "Chọn bản ghi mục tiêu", after: "—", delta: "—" };
  const previews = rows.map((row) => ({ id: row.id, ...previewScalar(change, row.value) }));
  if (previews.length === 1) return previews[0];
  return {
    before: previews.map((row) => `${row.id}: ${row.before}`).join("; "),
    after: previews.map((row) => `${row.id}: ${row.after}`).join("; "),
    delta: previews.map((row) => `${row.id}: ${row.delta}`).join("; "),
  };
}

function PreviewValue({ value, accent = false }: { value: string; accent?: boolean }) {
  return (
    <dd className={`mt-2 min-w-0 space-y-1.5 font-medium ${accent ? "text-emerald-400" : ""}`}>
      {value.split("; ").map((item, index) => {
        const separator = item.indexOf(": ");
        if (separator < 0) {
          return <span key={`${item}-${index}`} className="block break-words leading-5">{item}</span>;
        }
        return (
          <span
            key={`${item}-${index}`}
            className="grid min-w-0 grid-cols-[max-content_minmax(0,1fr)] gap-x-1.5 leading-5"
          >
            <span className="font-mono">{item.slice(0, separator)}:</span>
            <span className="min-w-0 break-words">{item.slice(separator + 2)}</span>
          </span>
        );
      })}
    </dd>
  );
}

export function ManualCrisisForm({
  onChecked,
  onConfirm,
  confirming,
}: {
  onChecked: (draft: ManualPlannerOutput) => void;
  onConfirm: () => void;
  confirming: boolean;
}) {
  const [contracts, setContracts] = useState<ContractOption[]>([]);
  const [contractId, setContractId] = useState("");
  const [options, setOptions] = useState<ManualOptions | null>(null);
  const [changes, setChanges] = useState<ChangeForm[]>([newChange()]);
  const [draftId, setDraftId] = useState<string | null>(null);
  const [version, setVersion] = useState<number | null>(null);
  const [checked, setChecked] = useState(false);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    fetch(apiUrl("/planner/manual/contracts"), {
      headers: { Accept: "application/json", ...API_REQUEST_HEADERS },
      signal: controller.signal,
    })
      .then((response) => readJson<ContractOption[]>(response))
      .then(setContracts)
      .catch((caught) => {
        if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "Không thể tải hợp đồng.");
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!contractId) return;
    const controller = new AbortController();
    fetch(apiUrl(`/planner/manual/contracts/${encodeURIComponent(contractId)}/options`), {
      headers: { Accept: "application/json", ...API_REQUEST_HEADERS },
      signal: controller.signal,
    })
      .then((response) => readJson<ManualOptions>(response))
      .then((loaded) => {
        setOptions(loaded);
        setChecked(false);
        setChanges((current) => current.map((change) => {
          if (change.target_path === "scope.number_of_orders") {
            return { ...change, before_value: String(loaded.contract_baseline.orders.length) };
          }
          if (change.target_path === "scope.number_of_provinces") {
            return { ...change, before_value: loaded.province_count_suggestion == null ? "" : String(loaded.province_count_suggestion), baseline_confirmed: false };
          }
          return change;
        }));
      })
      .catch((caught) => {
        if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "Không thể tải baseline.");
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, [contractId]);

  const setDirtyChanges = (next: ChangeForm[] | ((current: ChangeForm[]) => ChangeForm[])) => {
    setChecked(false);
    setChanges(next);
  };

  const updateChange = (id: string, patch: Partial<ChangeForm>) => {
    setDirtyChanges((current) => current.map((item) => item.id === id ? { ...item, ...patch } : item));
  };

  const selectTarget = (change: ChangeForm, path: string) => {
    const target = TARGETS[change.category].find((item) => item.path === path)!;
    let before = "";
    if (path === "scope.number_of_orders" && options) before = String(options.contract_baseline.orders.length);
    if (path === "scope.number_of_provinces" && options?.province_count_suggestion != null) before = String(options.province_count_suggestion);
    updateChange(change.id, {
      target_path: path,
      operation: target.operation,
      unit: target.unit,
      scope: target.scope,
      value: "",
      before_value: before,
      baseline_confirmed: false,
      target_record_ids: [],
      payment_schedule: [],
    });
  };

  const recordOptions = (change: ChangeForm): Array<{ id: string; label: string }> => {
    if (!options) return [];
    if (change.target_path.startsWith("orders.")) {
      return options.contract_baseline.orders.map((item) => ({ id: item.order_id, label: `${item.order_id} · ${item.status || "—"}` }));
    }
    if (change.target_path === "invoice.due_date") {
      return options.contract_baseline.invoices
        .filter((item) => !item.paid_date && !["paid", "settled", "cancelled", "canceled"].includes((item.status || "").toLowerCase()))
        .map((item) => ({ id: item.invoice_id, label: `${item.invoice_id} · ${item.due_date || "—"}` }));
    }
    if (change.target_path.startsWith("bank_product.")) {
      return options.bank_products.map((item) => ({
        id: String(item.bank_product_id || ""),
        label: `${item.bank_product_id || ""} · ${item.product_name || ""}`,
      })).filter((item) => item.id);
    }
    if (change.target_path.startsWith("credit_profile.")) {
      return options.credit_profiles.map((item) => ({
        id: String(item.credit_case_id || ""),
        label: `${item.credit_case_id || ""} · ${item.request_type || ""}`,
      })).filter((item) => item.id);
    }
    if (change.target_path === "cashflow.direct_cost") {
      return options.cashflow_months.map((month) => ({ id: month, label: month }));
    }
    return [];
  };

  const requiresRecords = (change: ChangeForm) =>
    change.scope.startsWith("SPECIFIC_") || ["BANK_PRODUCT", "CREDIT_PROFILE"].includes(change.scope);

  const checkForm = async () => {
    if (!contractId || !options || checking) return;
    setChecking(true);
    setError("");
    try {
      for (const change of changes) {
        if (!change.value.trim() && change.payment_schedule.length === 0) throw new Error("Mỗi thay đổi cần có giá trị mới.");
        if (!change.source_text.trim()) throw new Error("Mỗi thay đổi cần thông tin thực tế được công bố.");
        if (requiresRecords(change) && change.target_record_ids.length === 0) throw new Error("Hãy chọn ít nhất một bản ghi mục tiêu.");
        if (change.category === "scope" && !change.before_value.trim()) throw new Error("scope_change cần giá trị trước.");
        if (change.target_path === "scope.number_of_provinces" && !change.baseline_confirmed) throw new Error("Hãy xác nhận baseline số tỉnh trước khi kiểm tra.");
      }
      const payload = {
        contract_id: contractId,
        draft_id: draftId,
        expected_version: version,
        changes: changes.map((change) => ({
          category: change.category,
          target_path: change.target_path,
          operation: change.operation,
          value: change.payment_schedule.length
            ? change.payment_schedule.map((item) => (
                `${item.percentage}% ${item.label} · ${item.due_date || item.due_rule || "chưa có hạn"}`
              )).join("; ")
            : numericUnit(change.unit) ? Number(change.value) : change.value,
          unit: change.unit,
          scope: change.scope,
          target_record_ids: change.target_record_ids,
          before_value: change.before_value
            ? numericUnit(change.unit) ? Number(change.before_value) : change.before_value
            : null,
          baseline_confirmed: change.baseline_confirmed,
          payment_schedule: change.payment_schedule.map((item) => ({
            label: item.label,
            percentage: item.percentage,
            due_date: item.due_date,
            due_rule: item.due_rule,
          })),
          source_text: change.source_text,
        })),
      };
      const response = await fetch(apiUrl("/planner/manual/drafts/check"), {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", ...API_REQUEST_HEADERS },
        body: JSON.stringify(payload),
      });
      const result = await readJson<{ draft: ManualPlannerOutput; version: number }>(response);
      setDraftId(result.draft.draft_id);
      setVersion(result.version);
      setChecked(true);
      onChecked(result.draft);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Không thể kiểm tra form.");
    } finally {
      setChecking(false);
    }
  };

  const operationOptions = (change: ChangeForm) => {
    if (["contract.end_date", "orders.due_date", "invoice.due_date"].includes(change.target_path)) return ["SET", "DELAY_BY", "ADVANCE_BY"];
    if (change.target_path === "contract.payment_terms") return ["REPLACE_SCHEDULE"];
    if (change.target_path === "credit_profile.collateral_or_basis" && change.unit === "TEXT") return ["SET"];
    if (change.target_path.startsWith("scope.")) return change.unit === "TEXT" ? ["SET"] : ["SET", "INCREASE_BY", "DECREASE_BY"];
    return ["SET", "INCREASE_BY", "DECREASE_BY"];
  };

  const unitOptions = (change: ChangeForm) => {
    if (["contract.end_date", "orders.due_date", "invoice.due_date"].includes(change.target_path)) return change.operation === "SET" ? ["DATE"] : ["DAYS"];
    if (["orders.estimated_cost", "cashflow.direct_cost"].includes(change.target_path)) return change.operation === "SET" ? ["VND"] : ["VND", "PERCENT"];
    if (change.target_path === "contract.payment_terms") return ["TEXT", "SCHEDULE"];
    if (change.target_path === "credit_profile.collateral_or_basis") return ["TEXT", "PERCENT"];
    if (change.target_path.startsWith("bank_product.")) return ["PERCENT", "PERCENTAGE_POINTS"];
    return ["QUANTITY", "TEXT"];
  };

  const summary = useMemo(() => options ? `${options.contract.contract_id} · baseline #${options.baseline_session_id}` : "Chưa chọn baseline", [options]);

  return (
    <div className="space-y-5 p-5 sm:p-7">
      <div className="grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end">
        <label className="text-sm font-medium">
          Hợp đồng
          <select className={`${inputClass} mt-2`} value={contractId} onChange={(event) => { setLoading(Boolean(event.target.value)); setError(""); setContractId(event.target.value); setOptions(null); setDraftId(null); setVersion(null); setChecked(false); }} disabled={loading || Boolean(draftId)}>
            <option value="">Chọn hợp đồng…</option>
            {contracts.map((contract) => <option key={contract.contract_id} value={contract.contract_id}>{contract.contract_id} · {contract.customer_name || contract.description || "—"}</option>)}
          </select>
        </label>
        <span className="pb-3 text-xs text-[var(--fin-muted)]">{loading ? "Đang tải…" : summary}</span>
      </div>

      {changes.map((change, index) => {
        const records = recordOptions(change);
        const scheduleMode = change.target_path === "contract.payment_terms" && change.unit === "SCHEDULE";
        const preview = options ? changePreview(change, options) : null;
        return (
          <article key={change.id} className="rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] p-4">
            <div className="flex items-center justify-between gap-3">
              <h2 className="font-semibold">Thay đổi {index + 1}</h2>
              {changes.length > 1 && <button type="button" aria-label="Xóa thay đổi" onClick={() => setDirtyChanges((current) => current.filter((item) => item.id !== change.id))} className="text-red-400"><Trash2 className="size-4" /></button>}
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label className="text-xs text-[var(--fin-muted)]">Category
                <select className={`${inputClass} mt-1`} value={change.category} onChange={(event) => { const category = event.target.value as CrisisChange["category"]; const replacement = newChange(category); updateChange(change.id, { ...replacement, id: change.id }); }}>
                  {Object.entries(CATEGORY_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <label className="text-xs text-[var(--fin-muted)]">Trường bị ảnh hưởng
                <select className={`${inputClass} mt-1`} value={change.target_path} onChange={(event) => selectTarget(change, event.target.value)}>
                  {TARGETS[change.category].map((target) => <option key={target.path} value={target.path}>{target.label} · {target.path}</option>)}
                </select>
              </label>
              <label className="text-xs text-[var(--fin-muted)]">Phép thay đổi
                <select className={`${inputClass} mt-1`} value={change.operation} onChange={(event) => { const operation = event.target.value; const units = unitOptions({ ...change, operation }); updateChange(change.id, { operation, unit: units[0], value: "" }); }}>
                  {operationOptions(change).map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="text-xs text-[var(--fin-muted)]">Kiểu giá trị
                <select className={`${inputClass} mt-1`} value={change.unit} onChange={(event) => { const unit = event.target.value; const textOnlySet = unit === "TEXT" && (change.target_path.startsWith("scope.") || change.target_path === "credit_profile.collateral_or_basis"); updateChange(change.id, { unit, operation: textOnlySet ? "SET" : change.operation, value: "", payment_schedule: [] }); }}>
                  {unitOptions(change).map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              {change.target_path === "orders.estimated_cost" ? (
                <label className="text-xs text-[var(--fin-muted)]">Phạm vi order
                  <select className={`${inputClass} mt-1`} value={change.scope} onChange={(event) => updateChange(change.id, { scope: event.target.value, target_record_ids: [] })}>
                    <option value="REMAINING_ORDERS">Các order còn lại</option>
                    <option value="SPECIFIC_ORDERS">Order cụ thể</option>
                  </select>
                </label>
              ) : null}
              {change.target_path === "invoice.due_date" ? (
                <label className="text-xs text-[var(--fin-muted)]">Phạm vi invoice
                  <select className={`${inputClass} mt-1`} value={change.scope} onChange={(event) => updateChange(change.id, { scope: event.target.value, target_record_ids: [] })}>
                    <option value="UNPAID_INVOICES">Tất cả invoice chưa thanh toán</option>
                    <option value="SPECIFIC_INVOICES">Invoice cụ thể</option>
                  </select>
                </label>
              ) : null}
              {requiresRecords(change) && records.length > 0 ? (
                <label className="text-xs text-[var(--fin-muted)] sm:col-span-2">Bản ghi mục tiêu
                  <select multiple className="mt-1 min-h-24 w-full rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] p-2 text-sm" value={change.target_record_ids} onChange={(event) => updateChange(change.id, { target_record_ids: Array.from(event.target.selectedOptions, (option) => option.value) })}>
                    {records.map((record) => <option key={record.id} value={record.id}>{record.label}</option>)}
                  </select>
                </label>
              ) : null}
              {change.category === "scope" ? <label className="text-xs text-[var(--fin-muted)]">Giá trị trước
                <input className={`${inputClass} mt-1`} type={change.unit === "QUANTITY" ? "number" : "text"} value={change.before_value} onChange={(event) => updateChange(change.id, { before_value: event.target.value })} />
              </label> : null}
              {change.target_path === "scope.number_of_provinces" ? <label className="flex items-center gap-2 self-end pb-3 text-xs text-[var(--fin-muted)]">
                <input type="checkbox" checked={change.baseline_confirmed} onChange={(event) => updateChange(change.id, { baseline_confirmed: event.target.checked })} />
                Tôi đã đối chiếu và xác nhận baseline số tỉnh
              </label> : null}
              {!scheduleMode ? <label className="text-xs text-[var(--fin-muted)]">Giá trị mới / mức thay đổi
                <input className={`${inputClass} mt-1`} type={change.unit === "DATE" ? "date" : numericUnit(change.unit) ? "number" : "text"} step="any" value={change.value} onChange={(event) => updateChange(change.id, { value: event.target.value })} />
              </label> : null}
            </div>

            {scheduleMode ? <div className="mt-4 space-y-3 rounded-xl border border-[var(--fin-soft-border)] p-3">
              <div className="flex items-center justify-between"><p className="text-sm font-medium">Lịch thanh toán mới · tổng 100%</p><button type="button" onClick={() => updateChange(change.id, { payment_schedule: [...change.payment_schedule, newScheduleRow()] })} className="text-xs text-emerald-400">+ Thêm đợt</button></div>
              {change.payment_schedule.map((row) => <div key={row.id} className="grid gap-2 sm:grid-cols-[1fr_90px_145px_1fr_auto]">
                <input className={inputClass} placeholder="Milestone" value={row.label} onChange={(event) => updateChange(change.id, { payment_schedule: change.payment_schedule.map((item) => item.id === row.id ? { ...item, label: event.target.value } : item) })} />
                <input className={inputClass} type="number" placeholder="%" value={row.percentage || ""} onChange={(event) => updateChange(change.id, { payment_schedule: change.payment_schedule.map((item) => item.id === row.id ? { ...item, percentage: Number(event.target.value) } : item) })} />
                <input className={inputClass} type="date" value={row.due_date || ""} onChange={(event) => updateChange(change.id, { payment_schedule: change.payment_schedule.map((item) => item.id === row.id ? { ...item, due_date: event.target.value || null } : item) })} />
                <input className={inputClass} placeholder="Hoặc quy tắc đến hạn" value={row.due_rule || ""} onChange={(event) => updateChange(change.id, { payment_schedule: change.payment_schedule.map((item) => item.id === row.id ? { ...item, due_rule: event.target.value || null } : item) })} />
                <button type="button" onClick={() => updateChange(change.id, { payment_schedule: change.payment_schedule.filter((item) => item.id !== row.id) })}><Trash2 className="size-4 text-red-400" /></button>
              </div>)}
            </div> : null}

            {preview ? <dl className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-2 rounded-xl border border-[var(--fin-soft-border)] bg-black/10 p-2 text-xs">
              <div className="min-w-0 rounded-lg bg-white/[0.025] px-3 py-2.5">
                <dt className="text-[var(--fin-muted)]">Giá trị trước</dt>
                <PreviewValue value={preview.before} />
              </div>
              <div className="min-w-0 rounded-lg bg-white/[0.025] px-3 py-2.5">
                <dt className="text-[var(--fin-muted)]">Giá trị sau</dt>
                <PreviewValue value={preview.after} accent />
              </div>
              <div className="min-w-0 rounded-lg bg-white/[0.025] px-3 py-2.5">
                <dt className="text-[var(--fin-muted)]">Delta preview</dt>
                <PreviewValue value={preview.delta} />
              </div>
            </dl> : null}

            <label className="mt-4 block text-xs text-[var(--fin-muted)]">Thông tin thực tế được công bố
              <textarea className="mt-1 min-h-20 w-full rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] px-3 py-2 text-sm outline-none focus:border-emerald-500/60" value={change.source_text} onChange={(event) => updateChange(change.id, { source_text: event.target.value })} placeholder="Nội dung Crisis Card hoặc bằng chứng nhóm nhận được…" />
            </label>
          </article>
        );
      })}

      <button type="button" onClick={() => setDirtyChanges((current) => [...current, newChange()])} className="inline-flex items-center gap-2 rounded-xl border border-dashed border-emerald-500/40 px-4 py-2 text-sm text-emerald-400"><Plus className="size-4" /> Thêm thay đổi</button>

      {error ? <div className="flex items-start gap-2 rounded-xl border border-red-500/20 bg-red-500/10 p-3 text-sm text-red-400"><CircleAlert className="mt-0.5 size-4 shrink-0" />{error}</div> : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <button type="button" onClick={() => void checkForm()} disabled={!options || checking || confirming} className="inline-flex h-12 items-center justify-center gap-2 rounded-xl border border-emerald-500/40 font-semibold text-emerald-400 disabled:opacity-40">{checking ? <LoaderCircle className="size-4 animate-spin" /> : <Check className="size-4" />} Kiểm tra</button>
        <button type="button" onClick={onConfirm} disabled={!checked || checking || confirming} className="inline-flex h-12 items-center justify-center gap-2 rounded-xl bg-emerald-500 font-semibold text-emerald-950 disabled:bg-white/5 disabled:text-[var(--fin-muted)]">{confirming ? <LoaderCircle className="size-4 animate-spin" /> : <Check className="size-4" />} Xác nhận</button>
      </div>
      <p className="text-xs leading-5 text-[var(--fin-muted)]">Sau khi sửa bất kỳ trường nào, bạn phải kiểm tra lại trước khi xác nhận. Form không gọi Planner.</p>
    </div>
  );
}
