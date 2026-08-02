"use client";

import {
  Activity,
  CheckCircle2,
  CircleAlert,
  LoaderCircle,
  RotateCcw,
  Sigma,
  SkipForward,
  Wrench,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";

type PlannerTraceStep = {
  sequence: number;
  stage: string;
  component: string;
  status: string;
  occurred_at: string;
  elapsed_ms: number;
  details: Record<string, unknown>;
};

type PlannerImpactedNode = {
  canonical_key: string;
  node_type: string;
  depth: number;
  calculator: string | null;
  formula_id: string | null;
};

type PlannerChangeImpact = {
  change_id: string;
  target_key: string;
  impacted_node_count: number;
  required_calculators: string[];
};

type PlannerGraphSavings = {
  graph_node_count: number;
  graph_edge_count: number;
  impacted_node_count: number;
  skipped_node_count: number;
  node_reduction_ratio: number;
  full_rerun_calculators: string[];
  calculators_run: string[];
  skipped_calculators: string[];
  calculator_reduction_ratio: number;
};

type PlannerScenarioTrace = {
  scenario_id: string;
  graph_id: string;
  baseline_session_id: number;
  status: string;
  finance_sdk_agent_called: boolean;
  execution_mode: string;
  graph_mode: string;
  duration_ms: number;
  steps: PlannerTraceStep[];
  changed_nodes: string[];
  impacted_nodes: PlannerImpactedNode[];
  by_change: PlannerChangeImpact[];
  savings: PlannerGraphSavings;
};

/** Presentational cadence. The real run is in `duration_ms`, shown as-is. */
const REPLAY_STEP_MS = 260;

const STAGE_LABELS: Record<string, string> = {
  LOAD_CONTEXT: "Nạp context baseline",
  APPLY_FINANCE_CONDITIONS: "Áp điều kiện tài trợ",
  VERIFY_BASELINE: "Xác minh baseline snapshot",
  BUILD_GRAPH: "Dựng calculation graph",
  QUERY_GRAPH_IMPACT: "Truy vấn phạm vi ảnh hưởng",
  MERGE_GRAPH_IMPACTS: "Gộp phạm vi ảnh hưởng",
  RECALCULATE_FINANCE: "Tính lại Finance",
  VERIFY_CALCULATOR_COVERAGE: "Đối chiếu calculator đã chạy",
  BUILD_FINANCE_PACK: "Dựng Finance Pack cho scenario",
  PERSIST_SCENARIO: "Ghi scenario vào context",
};

const TOOL_LABELS: Record<string, string> = {
  load_and_validate: "Kiểm tra và chuẩn hóa dữ liệu đầu vào",
  reconcile_bank: "Đối soát hóa đơn với giao dịch ngân hàng",
  liquidity_funding: "Phân tích thanh khoản và nhu cầu vốn",
  classify_invoice: "Phân loại trạng thái hóa đơn",
  margin_analysis: "Phân tích biên lợi nhuận",
  missing_data: "Xác định dữ liệu tài chính còn thiếu",
  prepare_finance_handoff: "Lưu Finance Pack vào workflow context",
};

function formatNumber(value: number): string {
  return new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 1 }).format(value);
}

function formatPercent(ratio: number): string {
  return new Intl.NumberFormat("vi-VN", {
    style: "percent",
    maximumFractionDigits: 1,
  }).format(ratio);
}

/** One line of context per stage, pulled from the step's recorded details. */
function stageHighlight(step: PlannerTraceStep): string | null {
  const details = step.details || {};
  const read = (key: string): string | null => {
    const value = details[key];
    if (value === null || value === undefined) return null;
    if (Array.isArray(value)) return value.length ? value.join(", ") : null;
    return String(value);
  };

  if (step.stage === "BUILD_GRAPH") {
    const nodes = read("node_count");
    const edges = read("edge_count");
    return nodes ? `${nodes} node · ${edges ?? "?"} edge` : null;
  }
  if (step.stage === "QUERY_GRAPH_IMPACT") {
    const target = read("target_key");
    const count = read("impacted_node_count");
    return target ? `${target} → ${count ?? "0"} node bị ảnh hưởng` : null;
  }
  if (step.stage === "MERGE_GRAPH_IMPACTS") {
    return `${read("impacted_node_count") ?? "0"} node cần tính lại`;
  }
  if (step.stage === "RECALCULATE_FINANCE") {
    const calculators = read("calculators_run");
    return calculators ? `calculator: ${calculators}` : null;
  }
  if (step.stage === "VERIFY_CALCULATOR_COVERAGE") {
    const missing = read("missing_calculators");
    return missing ? `thiếu: ${missing}` : "không thiếu calculator nào";
  }
  if (step.stage === "VERIFY_BASELINE") {
    return read("schema_version");
  }
  if (step.stage === "LOAD_CONTEXT") {
    const contracts = read("contract_ids");
    return contracts ? `hợp đồng ${contracts}` : null;
  }
  if (step.stage === "PERSIST_SCENARIO") {
    return read("destination");
  }
  return null;
}

async function fetchTrace(
  scenarioId: string,
  signal: AbortSignal,
): Promise<PlannerScenarioTrace> {
  const response = await fetch(
    apiUrl(`/planner/scenarios/${encodeURIComponent(scenarioId)}/trace`),
    { signal, headers: { Accept: "application/json", ...API_REQUEST_HEADERS } },
  );
  const payload = (await response.json().catch(() => ({}))) as
    | PlannerScenarioTrace
    | { detail?: string };
  if (!response.ok || !("steps" in payload)) {
    throw new Error(
      "detail" in payload && typeof payload.detail === "string"
        ? payload.detail
        : `Không đọc được log tính toán (HTTP ${response.status}).`,
    );
  }
  return payload;
}

function StatTile({
  value,
  label,
  hint,
  tone,
}: {
  value: string;
  label: string;
  hint: string;
  tone: "emerald" | "amber" | "neutral";
}) {
  const valueColor =
    tone === "emerald"
      ? "text-emerald-400"
      : tone === "amber"
        ? "text-amber-300"
        : "text-[var(--fin-text)]";
  return (
    <div className="p-4">
      <p className={`font-mono text-2xl font-semibold tabular-nums ${valueColor}`}>
        {value}
      </p>
      <p className="mt-1 text-xs font-medium text-[var(--fin-text)]">{label}</p>
      <p className="mt-0.5 text-[11px] leading-4 text-[var(--fin-muted)]">{hint}</p>
    </div>
  );
}

export function FinanceRecomputeLog({
  scenarioId,
  /** Off when the caller already watched these steps arrive live. */
  autoReplay = true,
  /** Reports the calculators this scenario ran, so callers can show the same count. */
  onCalculatorsRun,
}: {
  scenarioId: string;
  autoReplay?: boolean;
  onCalculatorsRun?: (calculators: string[]) => void;
}) {
  const [trace, setTrace] = useState<PlannerScenarioTrace | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [revealed, setRevealed] = useState(0);

  // Reset during render when the panel is pointed at a different scenario, so
  // a stale replay never paints over the new one.
  const [loadedScenarioId, setLoadedScenarioId] = useState(scenarioId);
  if (loadedScenarioId !== scenarioId) {
    setLoadedScenarioId(scenarioId);
    setTrace(null);
    setError("");
    setLoading(true);
    setRevealed(0);
  }

  // Held in a ref so a new callback identity never refetches the trace.
  const onCalculatorsRunRef = useRef(onCalculatorsRun);
  useEffect(() => {
    onCalculatorsRunRef.current = onCalculatorsRun;
  }, [onCalculatorsRun]);

  useEffect(() => {
    const controller = new AbortController();
    fetchTrace(scenarioId, controller.signal)
      .then((payload) => {
        setTrace(payload);
        setRevealed(autoReplay ? 0 : payload.steps.length);
        onCalculatorsRunRef.current?.(payload.savings.calculators_run);
      })
      .catch((caught) => {
        if (caught instanceof DOMException && caught.name === "AbortError") return;
        setError(
          caught instanceof Error ? caught.message : "Không đọc được log tính toán.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [scenarioId, autoReplay]);

  const stepCount = trace?.steps.length ?? 0;
  useEffect(() => {
    if (!trace || revealed >= stepCount) return;
    const timer = window.setTimeout(
      () => setRevealed((current) => current + 1),
      REPLAY_STEP_MS,
    );
    return () => window.clearTimeout(timer);
  }, [trace, revealed, stepCount]);

  if (loading) {
    return (
      <div className="flex items-center gap-3 rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] px-5 py-8 text-sm text-[var(--fin-muted)]">
        <LoaderCircle className="size-4 animate-spin text-emerald-500" />
        Đang đọc log tính toán của scenario...
      </div>
    );
  }

  if (error || !trace) {
    return (
      <div className="flex items-start gap-2 rounded-2xl border border-rose-400/25 bg-rose-400/[0.07] px-5 py-4 text-sm text-rose-300">
        <CircleAlert className="mt-0.5 size-4 shrink-0" />
        {error || "Không có log tính toán."}
      </div>
    );
  }

  const { savings } = trace;
  const replaying = revealed < stepCount;

  return (
    <section className="overflow-hidden rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)]">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--fin-soft-border)] px-5 py-4">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-base font-semibold">
            <Sigma className="size-4 shrink-0 text-emerald-500" />
            Finance tính lại những gì sau Crisis Card
          </h3>
          <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">
            Finance Agent{" "}
            <span className="font-semibold text-amber-300">
              không được gọi
            </span>{" "}
            ({trace.execution_mode}). Graph quyết định phần nào phải tính lại;
            log dưới đây là các hàm engine đã chạy thật.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <span className="rounded-lg border border-[var(--fin-soft-border)] bg-white/[0.04] px-2.5 py-1.5 font-mono text-[11px] tabular-nums text-[var(--fin-muted)]">
            {formatNumber(trace.duration_ms)} ms
          </span>
          <button
            type="button"
            onClick={() => setRevealed(0)}
            disabled={replaying}
            title="Phát lại"
            aria-label="Phát lại log"
            className="flex size-8 items-center justify-center rounded-lg border border-[var(--fin-soft-border)] text-[var(--fin-muted)] transition hover:text-[var(--fin-text)] disabled:opacity-40"
          >
            <RotateCcw className="size-3.5" />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 divide-x divide-y divide-[var(--fin-soft-border)] border-b border-[var(--fin-soft-border)] sm:grid-cols-4 sm:divide-y-0">
        <StatTile
          tone="emerald"
          value={`${savings.calculators_run.length}/${savings.full_rerun_calculators.length}`}
          label="Tool phải chạy"
          hint={`Bỏ qua ${savings.skipped_calculators.length} tool Finance`}
        />
        <StatTile
          tone="emerald"
          value={formatPercent(savings.calculator_reduction_ratio)}
          label="Rút gọn tool"
          hint="So với chạy lại Finance đầy đủ"
        />
        <StatTile
          tone="amber"
          value={`${savings.impacted_node_count}/${savings.graph_node_count}`}
          label="Node tính lại"
          hint={`Bỏ qua ${savings.skipped_node_count} node`}
        />
        <StatTile
          tone="amber"
          value={formatPercent(savings.node_reduction_ratio)}
          label="Rút gọn node"
          hint={`${savings.graph_edge_count} edge trong graph`}
        />
      </div>

      <div className="border-b border-[var(--fin-soft-border)] p-5">
        <p className="text-xs font-semibold uppercase tracking-[0.12em] text-[var(--fin-muted)]">
          Tool Finance
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          {savings.full_rerun_calculators.map((tool) => {
            const ran = savings.calculators_run.includes(tool);
            return (
              <span
                key={tool}
                title={TOOL_LABELS[tool] ?? tool}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 font-mono text-[11px] ${
                  ran
                    ? "border-emerald-400/40 bg-emerald-400/10 text-emerald-300"
                    : "border-[var(--fin-soft-border)] bg-white/[0.02] text-[var(--fin-muted)]"
                }`}
              >
                {ran ? (
                  <Wrench className="size-3 shrink-0" />
                ) : (
                  <SkipForward className="size-3 shrink-0" />
                )}
                <span className={ran ? "" : "line-through decoration-1"}>{tool}</span>
              </span>
            );
          })}
        </div>
        {savings.calculators_run.length === 0 && (
          <p className="mt-3 text-xs leading-5 text-[var(--fin-muted)]">
            Không calculator nào phải chạy: các change chỉ chạm tới điều kiện mà
            Risk và Decision đọc, không chạm đầu vào tính toán của Finance.
          </p>
        )}
      </div>

      <div className="p-5">
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs font-semibold uppercase tracking-[0.12em] text-[var(--fin-muted)]">
            Hàm đã gọi
          </p>
          <span className="font-mono text-[11px] tabular-nums text-[var(--fin-muted)]">
            {Math.min(revealed, stepCount)}/{stepCount}
          </span>
        </div>

        <ol className="mt-3 space-y-1.5">
          {trace.steps.slice(0, revealed).map((step) => {
            const highlight = stageHighlight(step);
            return (
              <li
                key={step.sequence}
                className="flex items-start gap-3 rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] px-3 py-2.5"
              >
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-500" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                    <p className="text-sm font-medium">
                      {STAGE_LABELS[step.stage] ?? step.stage}
                    </p>
                    <span className="shrink-0 font-mono text-[10px] tabular-nums text-[var(--fin-muted)]">
                      +{formatNumber(step.elapsed_ms)} ms
                    </span>
                  </div>
                  <code className="mt-1 block break-all font-mono text-[10px] leading-4 text-emerald-400/80">
                    {step.component}
                  </code>
                  {highlight && (
                    <p className="mt-1 break-words text-[11px] leading-4 text-[var(--fin-muted)]">
                      {highlight}
                    </p>
                  )}
                </div>
              </li>
            );
          })}

          {replaying && (
            <li className="flex items-center gap-3 rounded-lg border border-dashed border-emerald-400/30 bg-emerald-400/[0.04] px-3 py-2.5">
              <LoaderCircle className="size-4 shrink-0 animate-spin text-emerald-500" />
              <span className="text-sm text-[var(--fin-muted)]">
                {STAGE_LABELS[trace.steps[revealed].stage] ??
                  trace.steps[revealed].stage}
                ...
              </span>
            </li>
          )}
        </ol>

        {!replaying && trace.by_change.length > 0 && (
          <div className="mt-5 border-t border-[var(--fin-soft-border)] pt-4">
            <p className="text-xs font-semibold uppercase tracking-[0.12em] text-[var(--fin-muted)]">
              Phạm vi theo từng change
            </p>
            <ul className="mt-3 space-y-2">
              {trace.by_change.map((change) => (
                <li
                  key={change.change_id}
                  className="rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] px-3 py-2.5"
                >
                  <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                    <code className="min-w-0 break-all font-mono text-[11px] text-emerald-400">
                      {change.target_key}
                    </code>
                    <span className="shrink-0 font-mono text-[10px] tabular-nums text-[var(--fin-muted)]">
                      {change.impacted_node_count} node
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] leading-4 text-[var(--fin-muted)]">
                    {change.required_calculators.length > 0
                      ? `Cần: ${change.required_calculators.join(", ")}`
                      : "Không cần calculator Finance"}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        )}

        {!replaying && (
          <p className="mt-4 flex items-start gap-2 text-[11px] leading-4 text-[var(--fin-muted)]">
            <Activity className="mt-0.5 size-3 shrink-0" />
            Nhịp phát lại là trình diễn; cột ms là thời gian thật engine ghi lại,
            tổng {formatNumber(trace.duration_ms)} ms.
          </p>
        )}
      </div>
    </section>
  );
}
