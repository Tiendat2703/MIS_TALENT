"use client";

import {
  AlertTriangle,
  ChevronDown,
  ArrowRight,
  Check,
  CheckCircle2,
  CircleDollarSign,
  Clock3,
  GitCompareArrows,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import { formatMetricValue } from "./scenario-dashboard-adapters";
import {
  NUMBER_TOKEN,
  normalizeNumericToken,
  numericTokens,
  presentDecisionReason,
  splitReasonConclusion,
} from "./decision-reason-presentation";
import type {
  ApprovalChange,
  CashflowPoint,
  DashboardMetric,
  DecisionViewModel,
  HumanGateViewModel,
  RiskViewModel,
} from "./scenario-dashboard-types";

export function EmptyScenarioPanel({ message }: { message: string }) {
  return (
    <div className="flex min-h-52 items-center justify-center rounded-xl border border-dashed border-[var(--fin-soft-border)] bg-[var(--fin-surface)] px-6 text-center">
      <div>
        <AlertTriangle className="mx-auto size-5 text-amber-300" aria-hidden="true" />
        <p className="mt-3 text-sm font-semibold text-[var(--fin-text)]">Chưa có dữ liệu để hiển thị</p>
        <p className="mt-1 max-w-md text-xs leading-5 text-[var(--fin-muted)]">{message}</p>
      </div>
    </div>
  );
}

export function BusinessMetrics({
  metrics,
  deltas,
}: {
  metrics: DashboardMetric[];
  deltas?: Map<string, string>;
}) {
  return (
    <section aria-label="Business result" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {metrics.map((item) => (
        <article key={item.key} className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--fin-muted)]">{item.label}</p>
            <CircleDollarSign className="size-3.5 text-emerald-300" aria-hidden="true" />
          </div>
          <p className="mt-3 font-mono text-xl font-semibold tabular-nums text-[var(--fin-text)]">{formatMetricValue(item)}</p>
          {deltas?.get(item.key) ? (
            <p className="mt-2 text-[10px] font-medium text-sky-300">{deltas.get(item.key)} so với baseline</p>
          ) : (
            <p className="mt-2 text-[10px] text-[var(--fin-muted)]">Dữ liệu từ FinancePack</p>
          )}
        </article>
      ))}
    </section>
  );
}

function monthX(index: number, length: number): number {
  return length <= 1 ? 50 : 8 + (index / (length - 1)) * 84;
}


function negativeMonthsBand(points: CashflowPoint[]): { x: number; width: number } | null {
  const negativeIndexes = points
    .map((point, index) => ({ index, value: point.projectedClosingCash }))
    .filter((item) => item.value !== null && item.value < 0)
    .map((item) => item.index);
  if (!negativeIndexes.length) return null;
  const start = Math.min(...negativeIndexes);
  const end = Math.max(...negativeIndexes);
  const halfStep = points.length > 1 ? 84 / (points.length - 1) / 2 : 10;
  const x1 = Math.max(8, monthX(start, points.length) - halfStep);
  const x2 = Math.min(92, monthX(end, points.length) + halfStep);
  return { x: x1, width: Math.max(x2 - x1, 1) };
}

function finalClosingCash(points: CashflowPoint[]): number | null {
  return [...points].reverse().find((point) => point.projectedClosingCash !== null)?.projectedClosingCash ?? null;
}

function formatCashCompact(value: number | null): string {
  if (value === null) return "—";
  const sign = value < 0 ? "-" : "";
  const abs = Math.abs(value);
  if (abs >= 1_000_000_000) return `${sign}${(abs / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ ₫`;
  if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 0 })} triệu ₫`;
  return `${sign}${abs.toLocaleString("vi-VN")} ₫`;
}

function cashflowPreliminaryAnalysis(points: CashflowPoint[], secondaryPoints?: CashflowPoint[]): string {
  const mainFinal = finalClosingCash(points);
  if (!secondaryPoints) {
    return mainFinal === null
      ? "Chưa đủ dữ liệu để đưa ra phân tích sơ bộ cho dòng tiền này."
      : `Dòng tiền cuối kỳ dự kiến đạt ${formatCashCompact(mainFinal)}.`;
  }
  const afterFinal = finalClosingCash(secondaryPoints);
  const band = negativeMonthsBand(secondaryPoints);
  const parts = [`Baseline kết thúc kỳ ở ${formatCashCompact(mainFinal)}, kịch bản khủng hoảng đưa về ${formatCashCompact(afterFinal)}.`];
  if (mainFinal !== null && afterFinal !== null) {
    const delta = afterFinal - mainFinal;
    parts.push(`Chênh lệch ${delta >= 0 ? "+" : ""}${formatCashCompact(delta)} so với baseline.`);
  }
  parts.push(
    band
      ? "Có giai đoạn dòng tiền dự kiến âm trong kịch bản khủng hoảng; cần chuẩn bị phương án bổ sung vốn trước khi tới thời điểm đó."
      : "Kịch bản khủng hoảng chưa đẩy dòng tiền xuống âm trong khoảng thời gian dự báo.",
  );
  return parts.join(" ");
}

export function CashflowChart({
  points,
  title = "Cashflow",
  secondaryPoints,
  tone = "before",
}: {
  points: CashflowPoint[];
  title?: string;
  secondaryPoints?: CashflowPoint[];
  tone?: "before" | "after";
}) {
  const allValues = [...points, ...(secondaryPoints ?? [])].flatMap((point) => [
    point.projectedClosingCash,
    point.cashReserveMinimum,
  ]).filter((value): value is number => value !== null);
  if (!allValues.length || !points.length) {
    return <EmptyScenarioPanel message="FinancePack không có chuỗi cashflow hợp lệ; hệ thống không sinh dữ liệu biểu đồ thay thế." />;
  }
  const min = Math.min(...allValues);
  const max = Math.max(...allValues);
  const range = max - min || 1;
  const negativeBand = negativeMonthsBand(secondaryPoints ?? points);
  // Percent-of-plot-height, measured from the bottom. Bars, gridlines and month
  // labels all derive from this one scale, so nothing can drift apart.
  const pctOf = (value: number) => ((value - min) / range) * 100;
  const gridValues = [100, 66.6, 33.3, 0].map((pct) => ({
    pct,
    value: min + (pct / 100) * range,
  }));
  const zeroPct = min < 0 && max > 0 ? pctOf(0) : null;
  // Columns grow from the zero line when the series crosses it, otherwise from
  // the axis floor, so a negative month reads as a bar hanging below zero.
  const basePct = zeroPct ?? 0;
  const reserveValue = points.find((point) => point.cashReserveMinimum !== null)?.cashReserveMinimum ?? null;
  const reservePct = reserveValue === null ? null : pctOf(reserveValue);
  const mainColor = tone === "after" ? "#fb923c" : "#38bdf8";
  const secondaryColor = "#fb923c";

  const groups = points.map((point, index) => {
    const after = secondaryPoints?.[index]?.projectedClosingCash ?? null;
    const series: Array<{ value: number | null; color: string; key: string }> = secondaryPoints
      ? [
          { value: point.projectedClosingCash, color: "#38bdf8", key: "before" },
          { value: after, color: secondaryColor, key: "after" },
        ]
      : [{ value: point.projectedClosingCash, color: mainColor, key: "main" }];

    return {
      month: point.month,
      bars: series.flatMap((entry) => {
        if (entry.value === null) return [];
        const valuePct = pctOf(entry.value);
        const belowReserve =
          point.cashReserveMinimum !== null && entry.value < point.cashReserveMinimum;
        // Compare mode must keep the series colours: a month where both sides
        // are negative would otherwise render as two identical red bars and
        // lose the baseline-versus-crisis reading. The sign is already legible
        // from the bar hanging below the zero line and the negative band.
        const fill = secondaryPoints
          ? entry.color
          : entry.value < 0
            ? "#f43f5e"
            : belowReserve
              ? "#fbbf24"
              : entry.color;
        return [{
          key: `${point.month}-${entry.key}`,
          bottom: Math.min(valuePct, basePct),
          height: Math.max(Math.abs(valuePct - basePct), 0.8),
          negative: entry.value < 0,
          fill,
        }];
      }),
    };
  });

  return (
    <section className="overflow-hidden rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.11em] text-emerald-300">Finance engine</p>
          <h3 className="mt-1 text-sm font-semibold text-[var(--fin-text)]">{title}</h3>
        </div>
        {!secondaryPoints && (
          <div className="flex flex-wrap gap-3 text-[10px] text-[var(--fin-muted)]">
            <span className="inline-flex items-center gap-1.5"><span className={`size-2 rounded-sm ${tone === "after" ? "bg-orange-400" : "bg-sky-400"}`} />Đạt dự trữ</span>
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-sm bg-amber-400" />Dưới dự trữ</span>
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-sm bg-rose-500" />Âm tiền mặt</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-3 bg-zinc-400" />Dự trữ tối thiểu</span>
          </div>
        )}
      </div>
      <div className={secondaryPoints ? "mt-4 grid gap-4 lg:grid-cols-[minmax(0,1fr)_11rem]" : undefined}>
        <div>
          <div className={`${secondaryPoints ? "" : "mt-4"} flex gap-2`}>
            <div className="relative h-56 w-16 shrink-0">
              {gridValues.map((entry) => (
                <span
                  key={entry.pct}
                  className="absolute right-0 translate-y-1/2 font-mono text-[9px] tabular-nums text-[var(--fin-muted)]"
                  style={{ bottom: `${entry.pct}%` }}
                >
                  {formatCashCompact(entry.value)}
                </span>
              ))}
            </div>

            <div className="relative h-56 min-w-0 flex-1" role="img" aria-label={title}>
              {gridValues.map((entry) => (
                <span
                  key={entry.pct}
                  aria-hidden="true"
                  className="absolute inset-x-0 border-t border-white/10"
                  style={{ bottom: `${entry.pct}%` }}
                />
              ))}
              {negativeBand ? (
                <span
                  aria-hidden="true"
                  className="absolute inset-y-0 bg-rose-500/10"
                  style={{
                    left: `${((negativeBand.x - 8) / 84) * 100}%`,
                    width: `${(negativeBand.width / 84) * 100}%`,
                  }}
                />
              ) : null}
              {reservePct !== null ? (
                <span
                  aria-hidden="true"
                  className="absolute inset-x-0 border-t border-dashed border-zinc-400/70"
                  style={{ bottom: `${reservePct}%` }}
                />
              ) : null}
              {zeroPct !== null ? (
                <span
                  aria-hidden="true"
                  className="absolute inset-x-0 border-t border-dashed border-rose-400/70"
                  style={{ bottom: `${zeroPct}%` }}
                />
              ) : null}

              <div
                className="absolute inset-0 grid"
                style={{ gridTemplateColumns: `repeat(${groups.length}, minmax(0, 1fr))` }}
              >
                {groups.map((group) => (
                  <div key={group.month} className="relative flex justify-center gap-0.5 px-1">
                    {group.bars.map((bar) => (
                      <span
                        key={bar.key}
                        className={`absolute w-[38%] max-w-9 ${bar.negative ? "rounded-b-[3px]" : "rounded-t-[3px]"}`}
                        style={{
                          bottom: `${bar.bottom}%`,
                          height: `${bar.height}%`,
                          backgroundColor: bar.fill,
                          left: group.bars.length > 1
                            ? `${bar.key.endsWith("before") ? 8 : 54}%`
                            : "31%",
                        }}
                      />
                    ))}
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="mt-1 flex gap-2">
            <span className="w-16 shrink-0" aria-hidden="true" />
            <div
              className="grid min-w-0 flex-1 font-mono text-[9px] text-[var(--fin-muted)]"
              style={{ gridTemplateColumns: `repeat(${groups.length}, minmax(0, 1fr))` }}
            >
              {groups.map((group) => (
                <span key={group.month} className="truncate text-center">{group.month.slice(2)}</span>
              ))}
            </div>
          </div>
        </div>
        {secondaryPoints ? (
          <ul className="space-y-2.5 text-[11px] leading-5 text-[var(--fin-muted)]">
            <li className="flex items-start gap-2"><span className="mt-1 size-2 shrink-0 rounded-sm bg-sky-400" />cột Baseline cashflow</li>
            <li className="flex items-start gap-2"><span className="mt-1 size-2 shrink-0 rounded-sm bg-orange-400" />cột Crisis cashflow</li>
            <li className="flex items-start gap-2"><span className="mt-1 size-2 shrink-0 rounded-full bg-zinc-400" />đường Minimum reserve (nét đứt)</li>
            {negativeBand ? <li className="flex items-start gap-2"><span className="mt-1 size-2 shrink-0 rounded-sm bg-rose-400/40" />highlight các tháng âm</li> : null}
          </ul>
        ) : null}
      </div>
      <div className="mt-4 border-t border-[var(--fin-soft-border)] pt-3">
        <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--fin-muted)]">Phân tích sơ bộ</p>
        <p className="mt-1.5 text-[11px] leading-5 text-[var(--fin-muted)]">{cashflowPreliminaryAnalysis(points, secondaryPoints)}</p>
      </div>
    </section>
  );
}

function riskTone(level: string | null): string {
  const normalized = level?.toUpperCase();
  if (normalized === "CRITICAL" || normalized === "HIGH") return "border-rose-400/25 bg-rose-400/[0.07] text-rose-200";
  if (normalized === "MEDIUM") return "border-amber-300/25 bg-amber-300/[0.07] text-amber-100";
  if (normalized === "LOW") return "border-emerald-400/25 bg-emerald-400/[0.07] text-emerald-200";
  return "border-[var(--fin-soft-border)] bg-white/[0.035] text-[var(--fin-muted)]";
}

const riskLevelLabels: Record<string, string> = {
  LOW: "Thấp",
  MEDIUM: "Trung bình",
  HIGH: "Cao",
  CRITICAL: "Nghiêm trọng",
};

const GAUGE_SEGMENTS: Array<{ from: number; to: number; color: string }> = [
  { from: 180, to: 135, color: "#10b981" },
  { from: 135, to: 90, color: "#84cc16" },
  { from: 90, to: 45, color: "#f59e0b" },
  { from: 45, to: 0, color: "#ef4444" },
];

/** Severity order the gauge reads left (safe) to right (severe). */
const GAUGE_SCALE = ["LOW", "MEDIUM", "HIGH", "CRITICAL"] as const;

/**
 * Angle for one severity, centred in its own arc segment. Returns null for a
 * value outside the scale: parking an unknown level at 90 degrees would read
 * as "medium" and quietly misstate the risk.
 */
function gaugeNeedleAngle(level: string | null): number | null {
  if (!level) return null;
  const index = GAUGE_SCALE.indexOf(level as (typeof GAUGE_SCALE)[number]);
  if (index < 0) return null;
  const span = 180 / GAUGE_SCALE.length;
  return 180 - span * (index + 0.5);
}

function polarPoint(cx: number, cy: number, r: number, angleDeg: number): { x: number; y: number } {
  const angleRad = (angleDeg * Math.PI) / 180;
  return { x: cx + r * Math.cos(angleRad), y: cy - r * Math.sin(angleRad) };
}

function gaugeArcPath(cx: number, cy: number, r: number, startAngle: number, endAngle: number): string {
  const start = polarPoint(cx, cy, r, startAngle);
  const end = polarPoint(cx, cy, r, endAngle);
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 0 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

/** Rule evaluation statuses as the Risk engine emits them. */
const riskStatusLabels: Record<string, string> = {
  TRIGGERED: "Đã kích hoạt",
  NOT_TRIGGERED: "Không kích hoạt",
  NOT_APPLICABLE: "Không áp dụng",
  INSUFFICIENT_EVIDENCE: "Thiếu bằng chứng",
  RULE_CONFIGURATION_ERROR: "Lỗi cấu hình rule",
  RULE_INACTIVE: "Rule ngừng áp dụng",
};

function riskStatusLabel(status: string): string {
  return riskStatusLabels[status.toUpperCase()] ?? status.replaceAll("_", " ");
}

/**
 * Rule messages the Risk engine emits in English, composed from a fixed set of
 * evidence sentences plus a verdict. Translated by exact phrase so an unmapped
 * sentence falls through unchanged rather than being dropped.
 */
const RISK_MESSAGE_PHRASES: Array<[string, string]> = [
  ["The governed evidence satisfies the rule condition.", "Bằng chứng đã kiểm chứng thoả điều kiện của rule."],
  ["The governed evidence does not satisfy the rule condition.", "Bằng chứng đã kiểm chứng không thoả điều kiện của rule."],
  ["Resolved directly from the highest-scoring linked bank transaction.", "Lấy trực tiếp từ giao dịch ngân hàng liên kết có điểm rủi ro cao nhất."],
  ["Resolved from the scoped Finance portfolio context derived from 09_CASHFLOW.", "Lấy từ bối cảnh danh mục Finance dựng từ 09_CASHFLOW."],
  ["Resolved as the estimate for allocated orders only.", "Chỉ tính trên ước lượng của các đơn hàng đã phân bổ."],
  ["Resolved as the expected margin rate for the complete contract.", "Lấy theo biên lợi nhuận kỳ vọng của toàn hợp đồng."],
  ["Resolved from the contract-scoped Finance funding need.", "Lấy từ nhu cầu vốn Finance ở phạm vi hợp đồng."],
  ["Resolved from the explicitly scoped execution-finance branch.", "Lấy từ nhánh execution-finance được chỉ định rõ."],
  ["No contract-linked transaction exists.", "Không có giao dịch nào gắn với hợp đồng này."],
  ["No portfolio transaction exists.", "Không có giao dịch nào ở phạm vi danh mục."],
  ["No partner-document release action exists in this run.", "Lần chạy này không có hành động gửi tài liệu ra đối tác."],
  ["No contract-specific funding request exists.", "Không có yêu cầu cấp vốn riêng cho hợp đồng này."],
  ["No banking recommendation has been generated.", "Chưa sinh khuyến nghị ngân hàng nào."],
  // RR-007 before and after a deadline Crisis Card: the pair a judge reads
  // side by side on the before/after dashboard.
  [
    "06_ORDERS provides due_date and status, but the governed data does not provide a reference_date for calculating delivery_delay_days.",
    "06_ORDERS có ngày đến hạn và trạng thái, nhưng dữ liệu được quản trị chưa cung cấp mốc ngày đối chiếu để tính số ngày trễ.",
  ],
  ["Runtime/generated timestamps are not valid business evidence.", "Thời điểm do hệ thống tự sinh không được coi là bằng chứng nghiệp vụ."],
  [
    "Derived as the scenario's delivery date minus the baseline commitment.",
    "Tính bằng ngày giao trong kịch bản trừ đi ngày cam kết ban đầu.",
  ],
  ["Derived from due_date and unfinished status as of", "Tính từ ngày đến hạn và trạng thái chưa hoàn tất, tính đến"],
  ["No unfinished order was overdue as of", "Không có đơn hàng chưa hoàn tất nào quá hạn tính đến"],
  ["No order/progress row exists for this contract in 06_ORDERS.", "Không có dòng đơn hàng hoặc tiến độ nào của hợp đồng này trong 06_ORDERS."],
  ["The observed and comparison values are not comparable.", "Giá trị quan sát và giá trị so sánh không cùng loại."],
  ["The rule condition cannot be parsed safely.", "Không phân tích an toàn được điều kiện của rule."],
  ["The rule metric has no governed evidence-source mapping.", "Metric của rule chưa có nguồn bằng chứng được kiểm soát."],
];

export function AssumptionTransition({
  before,
  after,
}: {
  before: RiskViewModel;
  after: RiskViewModel;
}) {
  // PUB-006 asks the team to explain why a decision moved. Part of that answer
  // is that the scenario had to assume something the baseline did not: pricing a
  // penalty only becomes necessary once a delay exists.
  //
  // Only that one state is worth a badge. "Unchanged" is the ordinary case and
  // labelling it adds noise; a dropped assumption said "no longer true", which
  // was simply wrong — a run ceasing to lean on an assumption does not make the
  // assumption false. Unlabelled therefore means "applies to both sides".
  const beforeIds = new Set(before.assumptions.map((item) => item.id));
  const afterIds = new Set(after.assumptions.map((item) => item.id));
  const merged = [
    ...after.assumptions,
    ...before.assumptions.filter((item) => !afterIds.has(item.id)),
  ];
  if (merged.length === 0) return null;

  return (
    <section className="rounded-xl border border-amber-400/25 bg-amber-400/[0.035] p-4">
      <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-amber-300">
        Giả định trước và sau
      </p>
      <ul className="mt-3 space-y-2">
        {merged.map((assumption) => {
          const isNew = !beforeIds.has(assumption.id) && afterIds.has(assumption.id);
          return (
            <li key={assumption.id} className="rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-bg)] p-3">
              <div className="flex items-start justify-between gap-3">
                <p className="text-xs leading-5 text-[var(--fin-text)]">{assumption.statement}</p>
                {isNew ? (
                  <span className="shrink-0 rounded border border-orange-400/35 px-1.5 py-0.5 font-mono text-[9px] text-orange-200">
                    phát sinh từ dữ kiện mới
                  </span>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function AssumptionMarker({
  ruleId,
  assumedRuleIds,
}: {
  ruleId: string;
  assumedRuleIds: Set<string>;
}) {
  // A judge reading "0 days late" asks why on the spot. Answering next to the
  // rule beats making them hunt for the assumption list further down.
  if (!assumedRuleIds.has(ruleId)) return null;
  return (
    <a
      href="#gia-dinh"
      className="mt-2.5 inline-flex items-center gap-1 rounded border border-amber-400/30 px-1.5 py-0.5 font-mono text-[9px] text-amber-200/90 transition hover:bg-amber-400/10"
    >
      dựa trên giả định
    </a>
  );
}

function localizeRiskMessage(message: string): string {
  let output = message;
  for (const [english, vietnamese] of RISK_MESSAGE_PHRASES) {
    output = output.split(english).join(vietnamese);
  }
  return output;
}

export function RiskGauge({
  level,
  triggeredCount,
  noRiskDetected = false,
}: {
  level: string | null;
  triggeredCount?: number | null;
  /** True when the pack was read and nothing fired, as opposed to unknown. */
  noRiskDetected?: boolean;
}) {
  const normalized = level?.toUpperCase() ?? null;
  // Nothing triggered parks the needle at the safe end of the arc. A level the
  // scale does not know still hides it: that is missing information, not safety.
  const needleAngle = gaugeNeedleAngle(normalized) ?? (noRiskDetected ? 180 : null);
  const tip = needleAngle === null ? null : polarPoint(50, 52, 32, needleAngle);

  return (
    <div className="flex flex-col items-center gap-3">
      <svg viewBox="0 0 100 62" role="img" aria-label={`Mức rủi ro: ${normalized ? riskLevelLabels[normalized] ?? normalized : "chưa xác định"}`} className="w-40 max-w-full">
        {GAUGE_SEGMENTS.map((segment) => (
          <path
            key={segment.from}
            d={gaugeArcPath(50, 52, 38, segment.from, segment.to)}
            fill="none"
            stroke={segment.color}
            strokeWidth="13"
            strokeLinecap="round"
          />
        ))}
        {tip ? (
          <line
            x1="50"
            y1="52"
            x2={tip.x.toFixed(2)}
            y2={tip.y.toFixed(2)}
            className="text-[var(--fin-text)]"
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
          />
        ) : null}
        <circle cx="50" cy="52" r="3.5" className="text-[var(--fin-text)]" fill="currentColor" />
      </svg>
      <span className={`-mt-1 rounded-md border px-3 py-1 text-[10px] font-bold uppercase tracking-[0.08em] ${level ? riskTone(level) : noRiskDetected ? "border-emerald-400/25 bg-emerald-400/[0.07] text-emerald-200" : riskTone(null)}`}>
        {normalized
          ? riskLevelLabels[normalized] ?? normalized
          : noRiskDetected
            ? "Không có rủi ro"
            : "Chưa xác định"}
      </span>
      {typeof triggeredCount === "number" ? (
        <span className="-mt-1.5 font-mono text-[10px] tabular-nums text-[var(--fin-muted)]">
          {triggeredCount} rule kích hoạt
        </span>
      ) : null}
    </div>
  );
}

export function RiskAnalysisCard({ risk }: { risk: RiskViewModel }) {
  const contractRuleReasons = risk.triggeredRules.filter((rule) => rule.scope === "CONTRACT");
  const portfolioRuleReasons = risk.triggeredRules.filter((rule) => rule.scope === "PORTFOLIO");
  if (!risk.available) return <EmptyScenarioPanel message="Risk Agent chưa trả RiskPack cho contract này." />;
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <p className="text-center text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--fin-muted)]">Phân tích rủi ro</p>

      <div className="mt-4 grid gap-5 sm:grid-cols-[10rem_minmax(0,1fr)] sm:items-start">
        <div className="flex flex-col items-center gap-2">
          <RiskGauge
            level={risk.contractLevel}
            noRiskDetected={risk.contractTriggeredCount === 0}
          />
          {risk.portfolioLevel ? (
            <p className="text-center text-[10px] leading-4 text-[var(--fin-muted)]">
              Danh mục: {riskLevelLabels[risk.portfolioLevel.toUpperCase()] ?? risk.portfolioLevel}
              {risk.portfolioTriggeredCount ? ` · ${risk.portfolioTriggeredCount} rule` : ""}
            </p>
          ) : null}
        </div>
        <div className="min-w-0">
          {contractRuleReasons.length ? (
            <ol className="space-y-3">
              {contractRuleReasons.slice(0, 6).map((rule, index) => (
                <li key={`${rule.ruleId}-${index}`}>
                  <p className="text-xs font-semibold text-[var(--fin-text)]">Lý do {index + 1} · {rule.ruleId}</p>
                  <p className="mt-0.5 text-xs leading-5 text-[var(--fin-muted)]">{localizeRiskMessage(rule.description)}</p>
                </li>
              ))}
            </ol>
          ) : (
            <p className="text-xs leading-5 text-[var(--fin-muted)]">
              Không rule nào kích hoạt trên chính hợp đồng này.
              {portfolioRuleReasons.length
                ? ` ${portfolioRuleReasons.length} rule dưới đây đến từ phạm vi danh mục.`
                : ""}
            </p>
          )}

          {portfolioRuleReasons.length ? (
            <details className="group mt-3 rounded-lg border border-[var(--fin-soft-border)] bg-white/[0.02]">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2">
                <span className="text-[10px] text-[var(--fin-muted)]">
                  {portfolioRuleReasons.length} rule phạm vi danh mục
                </span>
                <ChevronDown className="size-3.5 shrink-0 text-[var(--fin-muted)] transition-transform group-open:rotate-180" aria-hidden="true" />
              </summary>
              <ol className="space-y-2 px-3 pb-3">
                {portfolioRuleReasons.map((rule, index) => (
                  <li key={`${rule.ruleId}-portfolio-${index}`}>
                    <p className="text-[11px] font-semibold text-[var(--fin-text)]">{rule.ruleId}</p>
                    <p className="mt-0.5 text-[11px] leading-5 text-[var(--fin-muted)]">{localizeRiskMessage(rule.description)}</p>
                  </li>
                ))}
              </ol>
            </details>
          ) : null}
        </div>
      </div>

      <dl className="mt-5 grid grid-cols-3 gap-3 border-t border-[var(--fin-soft-border)] pt-4">
        <div className="rounded-lg bg-white/[0.035] p-3"><dt className="text-[10px] text-[var(--fin-muted)]">Rule của hợp đồng</dt><dd className="mt-1 font-mono text-lg font-semibold">{risk.contractTriggeredCount}</dd></div>
        <div className="rounded-lg bg-white/[0.035] p-3"><dt className="text-[10px] text-[var(--fin-muted)]">Rule danh mục</dt><dd className="mt-1 font-mono text-lg font-semibold">{risk.portfolioTriggeredCount}</dd></div>
        <div className="rounded-lg bg-white/[0.035] p-3"><dt className="text-[10px] text-[var(--fin-muted)]">Rule đã đánh giá</dt><dd className="mt-1 font-mono text-lg font-semibold">{risk.evaluatedCount ?? "—"}</dd></div>
      </dl>
      <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-[var(--fin-soft-border)] p-3 text-xs leading-5 text-[var(--fin-muted)]">
        <ShieldAlert className="mt-0.5 size-4 shrink-0 text-amber-300" aria-hidden="true" />
        <span>{risk.humanReviewRequired === null ? "Chưa có kết luận human review." : risk.humanReviewRequired ? "RiskPack yêu cầu human review." : "RiskPack không yêu cầu human review."}</span>
      </div>
      <RequiredActionList risk={risk} />
    </section>
  );
}

/**
 * 13_RISK_RULES states each rule's required action in English. A founder and a
 * panel of judges read Vietnamese, so the translation leads — but the original
 * stays underneath, because this column is the organizer's data and a screen
 * that shows only a paraphrase cannot be checked against the sheet. Showing both
 * makes the panel readable *and* auditable.
 *
 * An action the map does not know is shown as it came, never dropped.
 */
const REQUIRED_ACTION_VI: Record<string, string> = {
  "Temporarily hold transaction and require founder approval":
    "Tạm giữ giao dịch và yêu cầu nhà sáng lập phê duyệt",
  "Recommend working capital option or phase delivery":
    "Đề xuất phương án vốn lưu động hoặc chia giai đoạn giao hàng",
  "Flag pricing/cost review": "Đánh dấu cần rà soát giá bán và chi phí",
  "Human approval required": "Bắt buộc có người phê duyệt",
  "Ask for missing data or provide no-recommendation":
    "Yêu cầu bổ sung dữ liệu còn thiếu, hoặc không đưa khuyến nghị",
  "Escalate operations plan and penalty exposure":
    "Chuyển kế hoạch vận hành và khoản phạt có thể phải chịu lên cấp cao hơn",
};

function RequiredActionList({ risk }: { risk: RiskViewModel }) {
  // Prefer the per-rule form: "who must do what, because of which rule" is the
  // question sheet 17 calls recalculating the approval condition. Fall back to
  // the pack's flat list when a pack predates that field.
  const rows = risk.ruleActions.length
    ? risk.ruleActions
    : risk.actions.map((action) => ({
        ruleId: "",
        scope: "CONTRACT" as const,
        action,
        severity: null,
      }));
  if (!rows.length) return null;
  return (
    <div className="mt-4">
      <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-emerald-300">
        Hành động bắt buộc theo rule
      </p>
      <ul className="mt-2.5 space-y-2">
        {rows.map((row, index) => {
          const translated = REQUIRED_ACTION_VI[row.action];
          return (
            <li
              key={`${row.ruleId}-${index}`}
              className="rounded-lg bg-white/[0.03] p-2.5 ring-1 ring-inset ring-white/[0.05]"
            >
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                {row.ruleId ? (
                  <span className="rounded border border-[var(--fin-soft-border)] px-1.5 py-0.5 font-mono text-[9px] text-[var(--fin-muted)]">
                    {row.ruleId}
                    {row.scope === "PORTFOLIO" ? " · danh mục" : ""}
                  </span>
                ) : null}
                <span className="text-[11px] leading-5 text-[var(--fin-text)]">
                  {translated ?? row.action}
                </span>
              </div>
              {translated ? (
                <p className="mt-1 font-mono text-[9px] leading-4 text-[var(--fin-muted)]">
                  nguyên văn 13_RISK_RULES: {row.action}
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

const riskLevelRank: Record<string, number> = { LOW: 0, MEDIUM: 1, HIGH: 2, CRITICAL: 3 };

function riskChangeAnalysis(before: RiskViewModel, after: RiskViewModel): string[] {
  const lines: string[] = [];
  // The gauge reads contract scope, so the summary must describe the same thing.
  const beforeLevel = before.contractLevel?.toUpperCase() ?? null;
  const afterLevel = after.contractLevel?.toUpperCase() ?? null;

  if (!beforeLevel && !afterLevel) {
    lines.push("Không rule nào kích hoạt trên chính hợp đồng này ở cả hai kịch bản.");
  }

  if (beforeLevel || afterLevel) {
    // No rule fired is "clean", which is different from a severity we cannot read.
    const describe = (level: string | null, count: number) =>
      level ? riskLevelLabels[level] ?? level : count === 0 ? "không có rủi ro" : "chưa xác định";
    const beforeLabel = describe(beforeLevel, before.contractTriggeredCount);
    const afterLabel = describe(afterLevel, after.contractTriggeredCount);
    const beforeRank = beforeLevel ? riskLevelRank[beforeLevel] ?? null : null;
    const afterRank = afterLevel ? riskLevelRank[afterLevel] ?? null : null;
    let trend = "không đổi so với baseline";
    if (beforeRank !== null && afterRank !== null) {
      if (afterRank > beforeRank) trend = "tăng so với baseline";
      else if (afterRank < beforeRank) trend = "giảm so với baseline";
    }
    lines.push(`Mức rủi ro của hợp đồng: ${beforeLabel} → ${afterLabel} (${trend}).`);
  }

  const beforePortfolio = before.portfolioLevel?.toUpperCase() ?? null;
  const afterPortfolio = after.portfolioLevel?.toUpperCase() ?? null;
  if (beforePortfolio || afterPortfolio) {
    const label = (value: string | null) => (value ? riskLevelLabels[value] ?? value : "không có");
    lines.push(
      `Rủi ro thừa hưởng từ danh mục: ${label(beforePortfolio)} → ${label(afterPortfolio)}`
      + ` (${before.portfolioTriggeredCount} → ${after.portfolioTriggeredCount} rule), không phát sinh từ hợp đồng này.`,
    );
  }

  // An unchanged total can hide the composition flipping: a portfolio-wide hit
  // dropping while the contract itself gains one is a worse outcome, not a
  // neutral one, and "giảm so với baseline" alone would say the opposite.
  const ownBefore = before.contractTriggeredCount;
  const ownAfter = after.contractTriggeredCount;
  if (ownBefore !== ownAfter) {
    lines.push(
      ownAfter > ownBefore
        ? `Rủi ro của riêng hợp đồng: ${ownBefore} → ${ownAfter} (kịch bản làm phát sinh rủi ro mới trên chính hợp đồng này).`
        : `Rủi ro của riêng hợp đồng: ${ownBefore} → ${ownAfter} (giảm).`,
    );
  } else if (ownAfter > 0) {
    lines.push(`Rủi ro của riêng hợp đồng: ${ownAfter}, không đổi.`);
  }

  if (before.humanReviewRequired !== null || after.humanReviewRequired !== null) {
    if (before.humanReviewRequired !== after.humanReviewRequired) {
      lines.push(
        after.humanReviewRequired
          ? "Kịch bản khủng hoảng phát sinh yêu cầu human review mới."
          : "Kịch bản khủng hoảng không còn yêu cầu human review.",
      );
    } else {
      lines.push(after.humanReviewRequired ? "Cả hai kịch bản đều yêu cầu human review." : "Cả hai kịch bản đều không yêu cầu human review.");
    }
  }

  return lines.length ? lines : ["Chưa đủ dữ liệu để phân tích thay đổi rủi ro."];
}

export function RiskChangePanel({ before, after }: { before: RiskViewModel; after: RiskViewModel }) {
  const cards = [
    { label: "Trước", risk: before, border: "border-sky-400/25", text: "text-sky-300" },
    { label: "Sau kịch bản", risk: after, border: "border-orange-400/25", text: "text-orange-300" },
  ];
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <p className="text-center text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--fin-muted)]">Thay đổi rủi ro · cấp hợp đồng</p>
      <div className="mt-4 grid grid-cols-2 gap-3">
        {cards.map((item) => (
          <div key={item.label} className={`flex flex-col items-center gap-2 rounded-lg border p-3 ${item.border}`}>
            <RiskGauge
              level={item.risk.available ? item.risk.contractLevel : null}
              triggeredCount={item.risk.available ? item.risk.contractTriggeredCount : null}
              noRiskDetected={item.risk.available && item.risk.contractTriggeredCount === 0}
            />
            {item.risk.available && item.risk.portfolioLevel ? (
              <p className="text-center text-[10px] leading-4 text-[var(--fin-muted)]">
                Danh mục: {riskLevelLabels[item.risk.portfolioLevel.toUpperCase()] ?? item.risk.portfolioLevel}
                {item.risk.portfolioTriggeredCount ? ` · ${item.risk.portfolioTriggeredCount} rule` : ""}
              </p>
            ) : null}
            <p className={`text-[10px] font-semibold ${item.text}`}>{item.label}</p>
          </div>
        ))}
      </div>
      <div className="mt-5 border-t border-[var(--fin-soft-border)] pt-4">
        <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--fin-muted)]">Phân tích sơ bộ</p>
        <ul className="mt-1.5 space-y-1.5 text-[11px] leading-5 text-[var(--fin-muted)]">
          {riskChangeAnalysis(before, after).map((line) => <li key={line}>• {line}</li>)}
        </ul>
      </div>
    </section>
  );
}

const compareToneStyles: Record<"before" | "after", { border: string; badge: string; accent: string }> = {
  before: {
    border: "border-sky-400/25",
    badge: "border-sky-400/30 bg-sky-400/[0.1] text-sky-200",
    accent: "border-sky-400/20 bg-sky-400/[0.06]",
  },
  after: {
    border: "border-orange-400/25",
    badge: "border-orange-400/30 bg-orange-400/[0.1] text-orange-200",
    accent: "border-orange-400/20 bg-orange-400/[0.06]",
  },
};

function CompareToneBadge({ tone }: { tone: "before" | "after" }) {
  const style = compareToneStyles[tone];
  return (
    <span className={`rounded-md border px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-[0.06em] ${style.badge}`}>
      {tone === "before" ? "Before" : "After"}
    </span>
  );
}

export function HumanGateCard({
  gate,
  tone,
  precheckSlot,
}: {
  gate: HumanGateViewModel;
  tone?: "before" | "after";
  precheckSlot?: ReactNode;
}) {
  const style = tone ? compareToneStyles[tone] : null;
  // `tone` is only set by the compare view, where two of these sit side by side
  // and the default spacing makes the pair taller than the charts above them.
  const compact = Boolean(tone);
  const approvalExecuted = gate.status?.toUpperCase() === "EXECUTED"
    || gate.bankPrecheckStatus?.toUpperCase() === "COMPLETED";
  const approvalRejected = gate.status?.toUpperCase() === "REJECTED";
  // The panel has no controls of its own, so it never needed a line explaining
  // that it is read-only. Only say something when there is something to say.
  const gateNote = (approvalExecuted ? gate.note : null)
    || (gate.approvalId ? "Approval thật được xử lý ở bảng duyệt phía dưới dashboard." : null);
  return (
    <section className={`rounded-xl border bg-[var(--fin-surface)] ${compact ? "p-3.5" : "p-4 sm:p-5"} ${style?.border ?? "border-[var(--fin-soft-border)]"}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-[10px] font-semibold uppercase tracking-[0.11em] text-emerald-300">Human-gated bank API</p>
            {tone ? <CompareToneBadge tone={tone} /> : null}
          </div>
          <h3 className={`${compact ? "mt-0.5 text-[13px]" : "mt-1 text-sm"} font-semibold text-[var(--fin-text)]`}>Approval authority</h3>
        </div>
        {approvalExecuted ? (
          <CheckCircle2 className={`${compact ? "size-4" : "size-5"} shrink-0 text-emerald-300`} aria-hidden="true" />
        ) : gate.approvalId && !approvalRejected ? (
          <Clock3 className={`${compact ? "size-4" : "size-5"} shrink-0 text-amber-300`} aria-hidden="true" />
        ) : (
          <ShieldAlert className={`${compact ? "size-4" : "size-5"} shrink-0 ${approvalRejected ? "text-red-300" : "text-[var(--fin-muted)]"}`} aria-hidden="true" />
        )}
      </div>
      <dl className={`${compact ? "mt-3 space-y-1.5 text-[11px]" : "mt-4 space-y-2.5 text-xs"}`}>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Approval ID</dt><dd className="max-w-[65%] break-all text-right font-mono">{gate.approvalId ?? "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Trạng thái</dt><dd className="text-right font-semibold">{gate.status ?? "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Bank pre-check</dt><dd className="text-right">{gate.bankPrecheckStatus ?? "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Eligibility</dt><dd className="text-right font-mono">{approvalExecuted ? gate.eligibleScore ?? "—" : "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Request type</dt><dd className="text-right font-medium">{gate.requestType ? gate.requestType.replaceAll("_", " ") : "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Giá trị đề nghị</dt><dd className="text-right font-mono">{gate.requestedAmount != null ? formatMetricValue({ key: "requested-amount", label: "", value: gate.requestedAmount, format: "currency" }) : "Chưa cung cấp"}</dd></div>
      </dl>
      {gateNote ? (
        <p className={`rounded-lg bg-white/[0.035] leading-5 text-[var(--fin-muted)] ${compact ? "mt-3 p-2.5 text-[10px]" : "mt-4 p-3 text-[11px]"}`}>
          {gateNote}
        </p>
      ) : null}
      {precheckSlot}
    </section>
  );
}

const fundingTypeLabels: Record<string, string> = {
  PERFORMANCE_BOND: "Bảo lãnh thực hiện",
  TRADE_FINANCE: "Tài trợ thương mại / L/C",
  WORKING_CAPITAL: "Vốn lưu động",
  RECEIVABLE_FINANCING: "Tài trợ khoản phải thu",
};

function fundingLabel(type: string | null | undefined) {
  if (!type) return "—";
  return fundingTypeLabels[type] ?? type;
}

/** Fallback shown while the scenario-scoped approval request is unavailable. */
export function BankGateScenarioNote({ approval }: { approval?: ApprovalChange | null }) {
  const spec = approval?.after;
  const changed = Boolean(approval?.method_changed);
  return (
    <div className="mt-3 border-t border-[var(--fin-soft-border)] pt-3">
      <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--fin-muted)]">
        Approval kịch bản sẽ cần
      </p>
      {spec ? (
        <dl className="mt-2 space-y-1 text-[10px]">
          <div className="flex justify-between gap-3">
            <dt className="text-[var(--fin-muted)]">Phương thức</dt>
            <dd className="text-right font-medium text-[var(--fin-text)]">{fundingLabel(spec.funding_need_type)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-[var(--fin-muted)]">Tool precheck</dt>
            <dd className="text-right font-mono text-[var(--fin-text)]">{spec.tool ?? "không sinh request"}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-[var(--fin-muted)]">Sản phẩm</dt>
            <dd className="text-right text-[var(--fin-text)]">{spec.bank_product_name ?? "—"}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-[var(--fin-muted)]">Số tiền</dt>
            <dd className="text-right font-mono text-[var(--fin-text)]">
              {spec.capital_need != null
                ? formatMetricValue({ key: "capital-need", label: "", value: spec.capital_need, format: "currency" })
                : "—"}
            </dd>
          </div>
        </dl>
      ) : (
        <p className="mt-1 text-[10px] leading-4 text-[var(--fin-muted)]">
          Kịch bản này không sinh yêu cầu duyệt ngân hàng.
        </p>
      )}
      {changed ? (
        <ApprovalMethodMismatch approval={approval} tone="after" />
      ) : (
        <p className="mt-2 text-[10px] leading-4 text-[var(--fin-muted)]">
          Đang tải approval request riêng của After. Chỉ request có Approval ID mới gọi được bank API.
        </p>
      )}
    </div>
  );
}

/** Shown on both tabs: the pending approval no longer matches the scenario. */
export function ApprovalMethodMismatch({
  approval,
  tone,
}: {
  approval?: ApprovalChange | null;
  tone: "before" | "after";
}) {
  if (!approval?.method_changed) return null;
  const before = approval.before;
  const after = approval.after;
  return (
    <div className="mt-3 rounded-lg border border-rose-400/30 bg-rose-400/[0.08] p-2.5">
      <div className="flex items-center gap-1.5 text-rose-200">
        <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
        <p className="text-[10px] font-bold uppercase tracking-[0.08em]">Kịch bản đổi phương thức duyệt</p>
      </div>
      <p className="mt-1.5 text-[10px] leading-4 text-rose-100/90">
        {fundingLabel(before?.funding_need_type)} → {fundingLabel(after?.funding_need_type)}
      </p>
      <p className="mt-1 font-mono text-[10px] leading-4 text-rose-100/70">
        {before?.tool ?? "—"} → {after?.tool ?? "—"}
      </p>
      <p className="mt-1.5 text-[10px] leading-4 text-rose-100/90">
        {tone === "before"
          ? "Request Before giữ nguyên phương thức baseline; không áp dụng cho kịch bản."
          : "After có request riêng theo FinanceChange; không dùng Approval ID của Before."}
      </p>
    </div>
  );
}

/** Symbolic final-contract decision. Bank precheck approval is real and lives
 *  separately in the scenario-scoped Human-gated bank API panel above. */
export function ScenarioSymbolicApproval() {
  const [decided, setDecided] = useState<{ choice: "approved" | "rejected"; at: string } | null>(null);

  const decide = (choice: "approved" | "rejected") =>
    setDecided({ choice, at: new Date().toLocaleString("vi-VN") });

  return (
    <div className="mt-6 border-t border-[var(--fin-soft-border)] pt-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-[0.11em] text-orange-300">
          Phê duyệt theo kịch bản
        </p>
        <span className="inline-flex items-center gap-1 rounded-md border border-orange-400/30 bg-orange-400/[0.08] px-2 py-0.5 text-[9px] font-bold uppercase tracking-[0.08em] text-orange-200">
          Tượng trưng
        </span>
      </div>

      {decided ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[11px] font-semibold ${
              decided.choice === "approved"
                ? "border-emerald-400/30 bg-emerald-400/[0.09] text-emerald-200"
                : "border-rose-400/30 bg-rose-400/[0.09] text-rose-200"
            }`}
          >
            {decided.choice === "approved" ? <CheckCircle2 className="size-3.5" /> : <ShieldAlert className="size-3.5" />}
            {decided.choice === "approved" ? "Đã phê duyệt kịch bản" : "Đã từ chối kịch bản"}
          </span>
          <span className="text-[10px] text-[var(--fin-muted)]">{decided.at}</span>
          <button
            type="button"
            onClick={() => setDecided(null)}
            className="rounded-md border border-[var(--fin-soft-border)] px-2 py-1 text-[10px] text-[var(--fin-muted)] transition hover:text-[var(--fin-text)]"
          >
            Hoàn tác
          </button>
        </div>
      ) : (
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => decide("approved")}
            className="inline-flex items-center gap-1.5 rounded-md border border-emerald-400/30 bg-emerald-400/[0.09] px-3 py-1.5 text-[11px] font-semibold text-emerald-200 transition hover:bg-emerald-400/[0.16]"
          >
            <Check className="size-3.5" />
            Phê duyệt
          </button>
          <button
            type="button"
            onClick={() => decide("rejected")}
            className="inline-flex items-center gap-1.5 rounded-md border border-rose-400/30 bg-rose-400/[0.09] px-3 py-1.5 text-[11px] font-semibold text-rose-200 transition hover:bg-rose-400/[0.16]"
          >
            Từ chối
          </button>
        </div>
      )}

      <p className="mt-3 text-[10px] leading-4 text-[var(--fin-muted)]">
        Đây chỉ là quyết định hợp đồng giả lập nên không lưu vào database. Approval bank pre-check
        phía trên là request thật, tách riêng cho After và có thể phê duyệt ngay tại đây.
      </p>
    </div>
  );
}

const decisionOptionLabels: Record<string, string> = {
  APPROVE: "Nên duyệt",
  APPROVE_WITH_CONDITION: "Duyệt có điều kiện",
  TEMPORARY_REJECT_RISK: "Hold · chờ rà soát rủi ro",
  REJECT_MISSING_EVIDENCE: "Hold · chờ bổ sung dữ liệu",
  NO_SUITABLE_PRODUCT: "Chưa có phương án phù hợp",
  CONTINUE_AS_PLANNED: "Tiếp tục theo kế hoạch",
  CONTINUE_WITH_ACTIONS: "Tiếp tục kèm hành động",
  ESCALATE_FOR_REVIEW: "Chuyển cấp xem xét",
  RECOMMEND_RENEGOTIATION: "Đề nghị đàm phán lại",
  RECOMMEND_HOLD: "Hold · chờ rà soát",
  NEED_MORE_DATA: "Hold · chờ bổ sung dữ liệu",
  PENDING_ANALYSIS: "Đang chờ phân tích",
};

function DecisionRuleStatusBadge({ status }: { status: string }) {
  const normalized = status.toUpperCase();
  const isTriggered = normalized === "TRIGGERED";
  const needsEvidence = normalized === "INSUFFICIENT_EVIDENCE";
  const label = isTriggered ? "Có rủi ro" : needsEvidence ? "Cần thêm dữ liệu" : "Không dính rule";
  const styles = isTriggered
    ? "border-red-400/30 bg-red-400/[0.12] text-red-200"
    : needsEvidence
      ? "border-amber-300/25 bg-amber-300/[0.09] text-amber-100"
      : "border-emerald-400/25 bg-emerald-400/[0.09] text-emerald-200";
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-md border px-2 py-1 text-[10px] font-semibold ${styles}`}>
      <span className={`size-1.5 rounded-full ${isTriggered ? "bg-red-300" : needsEvidence ? "bg-amber-200" : "bg-emerald-300"}`} aria-hidden="true" />
      {label}
    </span>
  );
}

/**
 * Render a scenario reason with the figures the baseline never mentions marked
 * up. Both sides quote the same unchanged contract facts, so without this the
 * two columns read as identical prose.
 */
function highlightNewFigures(text: string, baseline: Set<string>): ReactNode {
  if (baseline.size === 0) return text;
  const parts: ReactNode[] = [];
  let cursor = 0;
  for (const match of text.matchAll(NUMBER_TOKEN)) {
    const raw = match[0];
    const token = normalizeNumericToken(raw);
    if (baseline.has(token)) continue;
    const start = match.index ?? 0;
    if (start > cursor) parts.push(text.slice(cursor, start));
    parts.push(
      <mark
        key={`${start}-${token}`}
        className="rounded bg-orange-400/20 px-1 font-semibold text-orange-200"
      >
        {raw}
      </mark>,
    );
    cursor = start + raw.length;
  }
  if (cursor === 0) return text;
  if (cursor < text.length) parts.push(text.slice(cursor));
  return parts;
}

function riskComparisonNote(before: RiskViewModel | undefined, after: RiskViewModel | undefined): string | null {
  if (!before || !after) return null;
  const beforeIds = new Set(
    before.triggeredRules
      .filter((rule) => rule.scope === "CONTRACT")
      .map((rule) => rule.ruleId),
  );
  const afterIds = new Set(
    after.triggeredRules
      .filter((rule) => rule.scope === "CONTRACT")
      .map((rule) => rule.ruleId),
  );
  const added = [...afterIds].filter((ruleId) => !beforeIds.has(ruleId));
  const removed = [...beforeIds].filter((ruleId) => !afterIds.has(ruleId));
  const changes: string[] = [];
  if (added.length) changes.push(`${added.join(", ")} mới kích hoạt`);
  if (removed.length) changes.push(`${removed.join(", ")} không còn kích hoạt`);
  return changes.length ? `So với Before: ${changes.join("; ")}.` : null;
}

function DecisionReasonBody({
  reason,
  index,
  baselineFigures,
  comparisonNote,
}: {
  reason: string;
  index: number;
  baselineFigures: Set<string>;
  comparisonNote?: string | null;
}) {
  const { conclusion, evidence } = index === 0
    ? splitReasonConclusion(reason)
    : { conclusion: reason, evidence: null };
  return (
    <div className="min-w-0">
      {comparisonNote ? (
        <p className="mb-2 text-xs font-semibold leading-5 text-orange-200">{comparisonNote}</p>
      ) : null}
      <p className="text-pretty text-sm font-medium leading-6 text-[var(--fin-text)]">
        {highlightNewFigures(conclusion, baselineFigures)}
      </p>
      {evidence ? (
        <p className="mt-2 border-l border-white/10 pl-3 text-pretty text-xs font-normal leading-5 text-[var(--fin-muted)]">
          <span className="font-semibold text-[var(--fin-muted)]">Căn cứ: </span>
          {highlightNewFigures(evidence, baselineFigures)}
        </p>
      ) : null}
    </div>
  );
}

export function DecisionCard({
  decision,
  baselineReasons,
  baselineRisk,
  risk,
  tone,
  identitySlot,
  infoSlot,
  actionsSlot,
  showAssumptions = true,
}: {
  decision: DecisionViewModel;
  risk?: RiskViewModel;
  tone?: "before" | "after";
  identitySlot?: ReactNode;
  infoSlot?: ReactNode;
  actionsSlot?: ReactNode;
  baselineReasons?: string[];
  baselineRisk?: RiskViewModel;
  /**
   * Compare mode sets this false. Two cards side by side would each repeat the
   * same assumption list, and the panel above them already says which ones the
   * scenario added — three copies of one fact on one screen. On a single view
   * there is nothing above to say it, so the card keeps its own.
   */
  showAssumptions?: boolean;
}) {
  // The Decision card answers "what is wrong with this contract"; a portfolio
  // hit is company-wide evidence it merely inherits.
  const contractRules = (risk?.triggeredRules ?? []).filter((rule) => rule.scope === "CONTRACT");
  const portfolioRules = (risk?.triggeredRules ?? []).filter((rule) => rule.scope === "PORTFOLIO");
  const evidenceGapRules = risk?.evidenceGapRules ?? [];
  const assumptions = risk?.assumptions ?? [];
  const assumedRuleIds = new Set(
    assumptions.flatMap((assumption) => assumption.affects),
  );
  const presentedReasons = decision.reasons.map(presentDecisionReason);
  const presentedBaselineReasons = (baselineReasons ?? []).map(presentDecisionReason);
  const baselineFigures = numericTokens(presentedBaselineReasons);
  const compareRiskNote = riskComparisonNote(baselineRisk, risk);
  if (!decision.available) return <EmptyScenarioPanel message="Decision Agent chưa trả Decision Card cho contract này." />;
  const style = tone ? compareToneStyles[tone] : null;
  return (
    <section className={`rounded-xl border bg-[var(--fin-surface)] p-4 sm:p-5 ${style?.border ?? "border-[var(--fin-soft-border)]"}`}>
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-[10px] font-semibold uppercase tracking-[0.11em] text-emerald-300">Decision Agent</p>
            {tone ? <CompareToneBadge tone={tone} /> : null}
          </div>
          <h3 className="mt-1 text-sm font-semibold text-[var(--fin-text)]">Decision card</h3>
        </div>
        <Sparkles className="size-5 text-emerald-300" aria-hidden="true" />
      </div>

      {identitySlot}

      {risk ? (
        <div className="mt-3 overflow-hidden rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-bg)] p-3">
          <p className="text-[10px] text-[var(--fin-muted)]">Mức rủi ro của hợp đồng</p>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            {risk.contractLevel ? (
              <span className={`inline-flex rounded-md border px-2 py-1 text-[10px] font-bold uppercase tracking-[0.08em] ${riskTone(risk.contractLevel)}`}>
                {riskLevelLabels[risk.contractLevel.toUpperCase()] ?? risk.contractLevel}
              </span>
            ) : (
              <span className="inline-flex rounded-md border border-emerald-400/25 bg-emerald-400/[0.07] px-2 py-1 text-[10px] font-bold uppercase tracking-[0.08em] text-emerald-200">
                Không có rủi ro
              </span>
            )}
            {risk.portfolioLevel ? (
              <span className="text-[10px] text-[var(--fin-muted)]">
                Danh mục: {riskLevelLabels[risk.portfolioLevel.toUpperCase()] ?? risk.portfolioLevel}
              </span>
            ) : null}
          </div>
        </div>
      ) : null}

      <section className="mt-4">
        <div className="flex items-center justify-between gap-3">
          <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-[var(--fin-muted)]">AI đề xuất</p>
          <span className="font-mono text-[10px] text-emerald-300">
            {decision.confidence == null ? "NO DATA CONFIDENCE" : `${decision.confidence}% DATA CONFIDENCE`}
          </span>
        </div>
        <p className="mt-2 text-sm font-semibold tracking-[-0.02em] text-[var(--fin-text)]">
          {decision.option ? decisionOptionLabels[decision.option] ?? decision.option : "—"}
        </p>
        <p className="mt-1 text-[10px] text-[var(--fin-muted)]">Trạng thái: {decision.status ?? "—"}</p>
        {decision.confidence != null && (
          <div className="mt-3 h-1 overflow-hidden rounded-full bg-white/[0.06]">
            <div className="h-full rounded-full bg-emerald-300 transition-[width] duration-500" style={{ width: `${decision.confidence}%` }} />
          </div>
        )}
        {decision.productName ? <p className="mt-2 text-[11px] text-[var(--fin-muted)]">Sản phẩm ngân hàng: <span className="font-semibold text-[var(--fin-text)]">{decision.productName}</span></p> : null}
      </section>

      <section className="mt-6 rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-bg)]/70 p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-[11px] font-semibold uppercase tracking-[0.11em] text-emerald-300">Vì sao AI đưa ra phương án này</p>
          {baselineFigures.size > 0 ? (
            <span className="text-[10px] text-[var(--fin-muted)]">
              <mark className="rounded bg-orange-400/20 px-1 font-semibold text-orange-200">số tô đậm</mark> là dữ kiện định lượng mới so với Before
            </span>
          ) : null}
        </div>
        <ol className="mt-4 space-y-3">
          {presentedReasons.map((reason, index) => (
            <li key={`reason-${index}`} className="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-3 rounded-lg bg-white/[0.035] px-3.5 py-3.5 ring-1 ring-inset ring-white/[0.055]">
              <span className="flex size-7 items-center justify-center rounded-md bg-emerald-400/[0.09] font-mono text-[10px] font-semibold text-emerald-200">{String(index + 1).padStart(2, "0")}</span>
              <DecisionReasonBody
                reason={reason}
                index={index}
                baselineFigures={baselineFigures}
                comparisonNote={index === 1 ? compareRiskNote : null}
              />
            </li>
          ))}
          {decision.reasons.length === 0 && (
            <li className="rounded-lg border border-dashed border-[var(--fin-soft-border)] px-4 py-5 text-sm leading-6 text-[var(--fin-muted)]">Decision Agent chưa trả lý do cho hợp đồng này.</li>
          )}
        </ol>
      </section>

      {/* The exam asks the Decision Card to state the limits of its own
          recommendation. These are those limits: facts the workbook does not
          record, which the run had to assume before it could produce a number.
          Reading them straight after the reasons is the point — the founder sees
          the conclusion and what it rests on together. */}
      {showAssumptions && assumptions.length > 0 ? (
        <section id="gia-dinh" className="mt-6 border-t border-[var(--fin-soft-border)] pt-5">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-[var(--fin-muted)]">Giả định và giới hạn của phương án</p>
            <span className="font-mono text-[10px] text-[var(--fin-muted)]">{assumptions.length} mục</span>
          </div>
          <ul className="mt-3 space-y-2">
            {assumptions.map((assumption) => (
              <li key={assumption.id} className="rounded-lg border border-amber-400/20 bg-amber-400/[0.045] p-3.5">
                <p className="text-sm leading-6 text-[var(--fin-text)]">{assumption.statement}</p>
                <p className="mt-2 text-xs leading-5 text-[var(--fin-muted)]">{assumption.basis}</p>
                <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                  {assumption.affects.map((item) => (
                    <span key={`${assumption.id}-a-${item}`} className="rounded border border-amber-400/25 px-1.5 py-0.5 font-mono text-[9px] text-amber-200/90">
                      chi phối {item}
                    </span>
                  ))}
                  {assumption.sourceSheets.map((item) => (
                    <span key={`${assumption.id}-s-${item}`} className="rounded border border-[var(--fin-soft-border)] px-1.5 py-0.5 font-mono text-[9px] text-[var(--fin-muted)]">
                      {item}
                    </span>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {risk ? (
        <section className="mt-6 border-t border-[var(--fin-soft-border)] pt-5">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-[var(--fin-muted)]">Rule rủi ro của hợp đồng</p>
            <span className="font-mono text-[10px] text-[var(--fin-muted)]">
              {risk.available
                ? `${contractRules.length} kích hoạt${evidenceGapRules.length ? ` · ${evidenceGapRules.length} chờ bằng chứng` : ""}`
                : "NO RISK PACK"}
            </span>
          </div>
          {risk.available ? (
            <div className="mt-3 space-y-2">
              {contractRules.map((rule, index) => (
                <article key={`${rule.ruleId}-${index}`} className="rounded-lg border border-red-400/25 bg-red-400/[0.07] p-3.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h4 className="text-sm font-semibold text-red-100">{rule.ruleId}</h4>
                      <p className="mt-1 font-mono text-[9px] uppercase tracking-[0.08em] text-[var(--fin-muted)]">{riskStatusLabel(rule.status)}</p>
                    </div>
                    <DecisionRuleStatusBadge status={rule.status} />
                  </div>
                  <p className="mt-3 text-xs leading-5 text-[var(--fin-muted)]">{localizeRiskMessage(rule.description)}</p>
                  <AssumptionMarker ruleId={rule.ruleId} assumedRuleIds={assumedRuleIds} />
                </article>
              ))}
              {contractRules.length === 0 && evidenceGapRules.length === 0 && (
                <div className="flex items-start gap-3 rounded-lg border border-emerald-400/20 bg-emerald-400/[0.055] p-4">
                  <Check className="mt-0.5 size-4 shrink-0 text-emerald-300" strokeWidth={2} aria-hidden="true" />
                  <div>
                    <p className="text-sm font-semibold text-emerald-100">Không có rủi ro gắn với hợp đồng</p>
                    <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">Các rule scope CONTRACT không ghi nhận rủi ro cho hợp đồng này.</p>
                  </div>
                </div>
              )}

              {/* An undecided rule is amber, never red: it is a gap in the
                  assessment, not a risk that fired. The Decision card names
                  these rules in its protective condition, so hiding them would
                  leave the founder unable to find what they were told to check. */}
              {evidenceGapRules.map((rule, index) => (
                <article key={`${rule.ruleId}-gap-${index}`} className="rounded-lg border border-amber-400/25 bg-amber-400/[0.06] p-3.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h4 className="text-sm font-semibold text-amber-100">{rule.ruleId}</h4>
                      <p className="mt-1 font-mono text-[9px] uppercase tracking-[0.08em] text-[var(--fin-muted)]">{riskStatusLabel(rule.status)}</p>
                    </div>
                    <DecisionRuleStatusBadge status={rule.status} />
                  </div>
                  <p className="mt-3 text-xs leading-5 text-[var(--fin-muted)]">{localizeRiskMessage(rule.description)}</p>
                  <p className="mt-2 text-[11px] leading-5 text-amber-200/80">
                    Chưa kết luận được, không tính vào mức rủi ro của hợp đồng.
                  </p>
                  <AssumptionMarker ruleId={rule.ruleId} assumedRuleIds={assumedRuleIds} />
                </article>
              ))}

              {portfolioRules.length > 0 ? (
                <details className="group rounded-lg border border-[var(--fin-soft-border)] bg-white/[0.02]">
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-3.5 py-3">
                    <span className="text-[11px] text-[var(--fin-muted)]">
                      {portfolioRules.length} rule ở phạm vi danh mục, không phát sinh từ hợp đồng này
                    </span>
                    <ChevronDown className="size-3.5 shrink-0 text-[var(--fin-muted)] transition-transform group-open:rotate-180" aria-hidden="true" />
                  </summary>
                  <div className="space-y-2 px-3.5 pb-3.5">
                    {portfolioRules.map((rule, index) => (
                      <article key={`${rule.ruleId}-portfolio-${index}`} className="rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-bg)] p-3">
                        <div className="flex items-start justify-between gap-3">
                          <h4 className="text-xs font-semibold text-[var(--fin-text)]">{rule.ruleId}</h4>
                          <span className="shrink-0 rounded border border-[var(--fin-soft-border)] px-1.5 py-0.5 text-[9px] font-semibold text-[var(--fin-muted)]">Danh mục</span>
                        </div>
                        <p className="mt-2 text-[11px] leading-5 text-[var(--fin-muted)]">{localizeRiskMessage(rule.description)}</p>
                      </article>
                    ))}
                  </div>
                </details>
              ) : null}
            </div>
          ) : (
            <div className="mt-3 rounded-lg border border-dashed border-[var(--fin-soft-border)] px-3.5 py-4">
              <p className="text-[11px] leading-5 text-[var(--fin-muted)]">Chưa có RiskPack thật cho hợp đồng này.</p>
            </div>
          )}
        </section>
      ) : null}

      <section className="mt-6 border-t border-[var(--fin-soft-border)] pt-5">
        <div className="flex items-center gap-2 text-emerald-300">
          <ShieldCheck className="size-3.5" strokeWidth={1.8} aria-hidden="true" />
          <p className="text-[10px] font-semibold uppercase tracking-[0.12em]">Điều kiện bảo vệ</p>
        </div>
        <ul className="mt-3 space-y-2.5">
          {decision.safeguards.map((safeguard, index) => (
            <li key={`safeguard-${index}`} className="flex gap-2.5 text-[11px] leading-5 text-[var(--fin-muted)]">
              <Check className="mt-1 size-3 shrink-0 text-emerald-300" strokeWidth={2} aria-hidden="true" />
              <span>{safeguard}</span>
            </li>
          ))}
          {decision.safeguards.length === 0 && (
            <li className="text-[11px] leading-5 text-[var(--fin-muted)]">Decision Agent chưa trả điều kiện bảo vệ.</li>
          )}
        </ul>
      </section>

      {infoSlot}
      {actionsSlot}
    </section>
  );
}

export function DecisionTransition({ before, after }: { before: DecisionViewModel; after: DecisionViewModel }) {
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex items-center gap-2 text-emerald-300"><GitCompareArrows className="size-4" /><p className="text-[10px] font-semibold uppercase tracking-[0.11em]">Decision transition</p></div>
      <div className="mt-4 grid items-center gap-3 sm:grid-cols-[1fr_auto_1fr]">
        <div className="rounded-lg border border-sky-400/20 bg-sky-400/[0.06] p-4"><p className="text-[10px] text-sky-300">Before</p><p className="mt-2 text-sm font-semibold">{before.option ?? "—"}</p></div>
        <ArrowRight className="mx-auto size-4 rotate-90 text-[var(--fin-muted)] sm:rotate-0" aria-hidden="true" />
        <div className="rounded-lg border border-orange-400/20 bg-orange-400/[0.06] p-4"><p className="text-[10px] text-orange-300">After</p><p className="mt-2 text-sm font-semibold">{after.option ?? "—"}</p></div>
      </div>
    </section>
  );
}
