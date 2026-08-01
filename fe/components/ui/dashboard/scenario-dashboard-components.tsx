import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  CircleDollarSign,
  GitCompareArrows,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { ReactNode } from "react";

import { formatMetricValue } from "./scenario-dashboard-adapters";
import type {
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

function chartPath(
  points: CashflowPoint[],
  accessor: (point: CashflowPoint) => number | null,
  min: number,
  range: number,
): string {
  const available = points
    .map((point, index) => ({ value: accessor(point), index }))
    .filter((item): item is { value: number; index: number } => item.value !== null);
  return available.map((item, pointIndex) => {
    const x = monthX(item.index, points.length);
    const y = 88 - ((item.value - min) / range) * 72;
    return `${pointIndex === 0 ? "M" : "L"} ${x.toFixed(2)} ${y.toFixed(2)}`;
  }).join(" ");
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
  const mainPath = chartPath(points, (point) => point.projectedClosingCash, min, range);
  const reservePath = chartPath(points, (point) => point.cashReserveMinimum, min, range);
  const secondaryPath = secondaryPoints
    ? chartPath(secondaryPoints, (point) => point.projectedClosingCash, min, range)
    : "";
  const negativeBand = negativeMonthsBand(secondaryPoints ?? points);
  const mainColor = tone === "after" ? "#fb923c" : "#38bdf8";
  const secondaryColor = "#fb923c";
  const reserveColor = "#a1a1aa";

  return (
    <section className="overflow-hidden rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.11em] text-emerald-300">Finance engine</p>
          <h3 className="mt-1 text-sm font-semibold text-[var(--fin-text)]">{title}</h3>
        </div>
        {!secondaryPoints && (
          <div className="flex flex-wrap gap-3 text-[10px] text-[var(--fin-muted)]">
            <span className="inline-flex items-center gap-1.5"><span className={`size-2 rounded-full ${tone === "after" ? "bg-orange-400" : "bg-sky-400"}`} />Tiền cuối kỳ</span>
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-full bg-zinc-400" />Dự trữ tối thiểu</span>
          </div>
        )}
      </div>
      <div className={secondaryPoints ? "mt-4 grid gap-4 lg:grid-cols-[minmax(0,1fr)_11rem]" : undefined}>
        <div>
          <svg viewBox="0 0 100 100" role="img" aria-label={title} className={`${secondaryPoints ? "" : "mt-4"} h-52 w-full overflow-visible`}>
            {[16, 40, 64, 88].map((y) => <line key={y} x1="8" x2="92" y1={y} y2={y} stroke="currentColor" className="text-white/10" strokeWidth="0.4" />)}
            {negativeBand ? <rect x={negativeBand.x} y="8" width={negativeBand.width} height="84" fill="#f43f5e" opacity="0.14" /> : null}
            {reservePath ? <path d={reservePath} fill="none" stroke={reserveColor} strokeWidth="1.2" strokeDasharray="3 2" /> : null}
            {mainPath ? <path d={mainPath} fill="none" stroke={mainColor} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /> : null}
            {secondaryPath ? <path d={secondaryPath} fill="none" stroke={secondaryColor} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /> : null}
          </svg>
          <div className="mt-1 flex justify-between font-mono text-[9px] text-[var(--fin-muted)]">
            <span>{points[0]?.month}</span>
            <span>{points.at(-1)?.month}</span>
          </div>
        </div>
        {secondaryPoints ? (
          <ul className="space-y-2.5 text-[11px] leading-5 text-[var(--fin-muted)]">
            <li className="flex items-start gap-2"><span className="mt-1 size-2 shrink-0 rounded-full bg-sky-400" />đường Baseline cashflow</li>
            <li className="flex items-start gap-2"><span className="mt-1 size-2 shrink-0 rounded-full bg-orange-400" />đường Crisis cashflow</li>
            <li className="flex items-start gap-2"><span className="mt-1 size-2 shrink-0 rounded-full bg-zinc-400" />đường Minimum reserve</li>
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

const GAUGE_NEEDLE_ANGLE: Record<string, number> = {
  LOW: 157.5,
  MEDIUM: 112.5,
  HIGH: 67.5,
  CRITICAL: 22.5,
};

function polarPoint(cx: number, cy: number, r: number, angleDeg: number): { x: number; y: number } {
  const angleRad = (angleDeg * Math.PI) / 180;
  return { x: cx + r * Math.cos(angleRad), y: cy - r * Math.sin(angleRad) };
}

function gaugeArcPath(cx: number, cy: number, r: number, startAngle: number, endAngle: number): string {
  const start = polarPoint(cx, cy, r, startAngle);
  const end = polarPoint(cx, cy, r, endAngle);
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 0 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

export function RiskGauge({ level }: { level: string | null }) {
  const normalized = level?.toUpperCase() ?? null;
  const needleAngle = normalized ? GAUGE_NEEDLE_ANGLE[normalized] ?? 90 : 90;
  const tip = polarPoint(50, 52, 32, needleAngle);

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
        <circle cx="50" cy="52" r="3.5" className="text-[var(--fin-text)]" fill="currentColor" />
      </svg>
      <span className={`-mt-1 rounded-md border px-3 py-1 text-[10px] font-bold uppercase tracking-[0.08em] ${riskTone(level)}`}>
        {normalized ? riskLevelLabels[normalized] ?? normalized : "Risk"}
      </span>
    </div>
  );
}

export function RiskAnalysisCard({ risk }: { risk: RiskViewModel }) {
  if (!risk.available) return <EmptyScenarioPanel message="Risk Agent chưa trả RiskPack cho contract này." />;
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <p className="text-center text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--fin-muted)]">Risk analyst</p>

      <div className="mt-4 grid gap-5 sm:grid-cols-[10rem_minmax(0,1fr)] sm:items-start">
        <RiskGauge level={risk.level} />
        <div className="min-w-0">
          {risk.reasons.length ? (
            <ol className="space-y-3">
              {risk.reasons.slice(0, 6).map((reason, index) => (
                <li key={`${index}-${reason.slice(0, 24)}`}>
                  <p className="text-xs font-semibold text-[var(--fin-text)]">Reason #{index + 1}</p>
                  <p className="mt-0.5 text-xs leading-5 text-[var(--fin-muted)]">{reason}</p>
                </li>
              ))}
            </ol>
          ) : (
            <p className="text-xs leading-5 text-[var(--fin-muted)]">Không có rule nào bị vi phạm cho contract này.</p>
          )}
        </div>
      </div>

      <dl className="mt-5 grid grid-cols-2 gap-3 border-t border-[var(--fin-soft-border)] pt-4">
        <div className="rounded-lg bg-white/[0.035] p-3"><dt className="text-[10px] text-[var(--fin-muted)]">Rule kích hoạt</dt><dd className="mt-1 font-mono text-lg font-semibold">{risk.triggeredCount ?? "—"}</dd></div>
        <div className="rounded-lg bg-white/[0.035] p-3"><dt className="text-[10px] text-[var(--fin-muted)]">Rule đã đánh giá</dt><dd className="mt-1 font-mono text-lg font-semibold">{risk.evaluatedCount ?? "—"}</dd></div>
      </dl>
      <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-[var(--fin-soft-border)] p-3 text-xs leading-5 text-[var(--fin-muted)]">
        <ShieldAlert className="mt-0.5 size-4 shrink-0 text-amber-300" aria-hidden="true" />
        <span>{risk.humanReviewRequired === null ? "Chưa có kết luận human review." : risk.humanReviewRequired ? "RiskPack yêu cầu human review." : "RiskPack không yêu cầu human review."}</span>
      </div>
      {risk.actions.length ? <ul className="mt-3 space-y-2 text-[11px] leading-5 text-[var(--fin-muted)]">{risk.actions.slice(0, 3).map((action) => <li key={action}>• {action}</li>)}</ul> : null}
    </section>
  );
}

const riskLevelRank: Record<string, number> = { LOW: 0, MEDIUM: 1, HIGH: 2, CRITICAL: 3 };

function riskChangeAnalysis(before: RiskViewModel, after: RiskViewModel): string[] {
  const lines: string[] = [];
  const beforeLevel = before.level?.toUpperCase() ?? null;
  const afterLevel = after.level?.toUpperCase() ?? null;

  if (beforeLevel || afterLevel) {
    const beforeLabel = beforeLevel ? riskLevelLabels[beforeLevel] ?? beforeLevel : "chưa xác định";
    const afterLabel = afterLevel ? riskLevelLabels[afterLevel] ?? afterLevel : "chưa xác định";
    const beforeRank = beforeLevel ? riskLevelRank[beforeLevel] ?? null : null;
    const afterRank = afterLevel ? riskLevelRank[afterLevel] ?? null : null;
    let trend = "không đổi so với baseline";
    if (beforeRank !== null && afterRank !== null) {
      if (afterRank > beforeRank) trend = "tăng so với baseline";
      else if (afterRank < beforeRank) trend = "giảm so với baseline";
    }
    lines.push(`Mức rủi ro: ${beforeLabel} → ${afterLabel} (${trend}).`);
  }

  if (before.triggeredCount !== null || after.triggeredCount !== null) {
    const delta = (after.triggeredCount ?? 0) - (before.triggeredCount ?? 0);
    lines.push(`Rule kích hoạt: ${before.triggeredCount ?? "—"} → ${after.triggeredCount ?? "—"}${delta !== 0 ? ` (${delta > 0 ? "+" : ""}${delta})` : ""}.`);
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
    { label: "Before", risk: before, border: "border-sky-400/25", text: "text-sky-300" },
    { label: "After", risk: after, border: "border-orange-400/25", text: "text-orange-300" },
  ];
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <p className="text-center text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--fin-muted)]">Risk change</p>
      <div className="mt-4 grid grid-cols-2 gap-3">
        {cards.map((item) => (
          <div key={item.label} className={`flex flex-col items-center gap-2 rounded-lg border p-3 ${item.border}`}>
            <RiskGauge level={item.risk.available ? item.risk.level : null} />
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
  return (
    <section className={`rounded-xl border bg-[var(--fin-surface)] p-4 sm:p-5 ${style?.border ?? "border-[var(--fin-soft-border)]"}`}>
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-[10px] font-semibold uppercase tracking-[0.11em] text-emerald-300">Human gate API</p>
            {tone ? <CompareToneBadge tone={tone} /> : null}
          </div>
          <h3 className="mt-1 text-sm font-semibold text-[var(--fin-text)]">Approval authority</h3>
        </div>
        {gate.approvalId ? <CheckCircle2 className="size-5 text-emerald-300" aria-hidden="true" /> : <ShieldAlert className="size-5 text-[var(--fin-muted)]" aria-hidden="true" />}
      </div>
      <dl className="mt-4 space-y-2.5 text-xs">
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Approval ID</dt><dd className="max-w-[65%] break-all text-right font-mono">{gate.approvalId ?? "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Trạng thái</dt><dd className="text-right font-semibold">{gate.status ?? "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Bank pre-check</dt><dd className="text-right">{gate.bankPrecheckStatus ?? "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Eligibility</dt><dd className="text-right font-mono">{gate.eligibleScore ?? "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Request type</dt><dd className="text-right font-medium">{gate.requestType ? gate.requestType.replaceAll("_", " ") : "—"}</dd></div>
        <div className="flex justify-between gap-4"><dt className="text-[var(--fin-muted)]">Giá trị đề nghị</dt><dd className="text-right font-mono">{gate.requestedAmount != null ? formatMetricValue({ key: "requested-amount", label: "", value: gate.requestedAmount, format: "currency" }) : "Chưa cung cấp"}</dd></div>
      </dl>
      <p className="mt-4 rounded-lg bg-white/[0.035] p-3 text-[11px] leading-5 text-[var(--fin-muted)]">
        {gate.approvalId ? gate.note || "Approval thật đang được quản lý ở mục Human-gated bank API bên dưới." : "Không có approval_id thật nên khu vực này chỉ đọc và không tạo hành động giả."}
      </p>
      {precheckSlot}
    </section>
  );
}

export function BankGateScenarioNote() {
  return (
    <div className="mt-4 border-t border-[var(--fin-soft-border)] pt-4">
      <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--fin-muted)]">Human-gated bank API</p>
      <p className="mt-1.5 text-[11px] leading-5 text-[var(--fin-muted)]">
        Số liệu ở trên là theo kịch bản (chưa qua duyệt thực tế). Phê duyệt và gọi bank API thực hiện ở tab Before, áp dụng cho hợp đồng thật.
      </p>
    </div>
  );
}

export function DecisionActionsScenarioNote() {
  return (
    <div className="mt-6 border-t border-[var(--fin-soft-border)] pt-5">
      <p className="text-[11px] leading-5 text-[var(--fin-muted)]">
        Phê duyệt/từ chối hợp đồng thực hiện ở tab Before, áp dụng cho hợp đồng thật (không theo kịch bản).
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

export function DecisionCard({
  decision,
  risk,
  tone,
  identitySlot,
  infoSlot,
  actionsSlot,
}: {
  decision: DecisionViewModel;
  risk?: RiskViewModel;
  tone?: "before" | "after";
  identitySlot?: ReactNode;
  infoSlot?: ReactNode;
  actionsSlot?: ReactNode;
}) {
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
        <p className="text-[11px] font-semibold uppercase tracking-[0.11em] text-emerald-300">Vì sao AI đưa ra phương án này</p>
        <ol className="mt-4 space-y-3">
          {decision.reasons.map((reason, index) => (
            <li key={`reason-${index}`} className="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-3 rounded-lg bg-white/[0.035] px-3.5 py-3.5 ring-1 ring-inset ring-white/[0.055]">
              <span className="flex size-7 items-center justify-center rounded-md bg-emerald-400/[0.09] font-mono text-[10px] font-semibold text-emerald-200">{String(index + 1).padStart(2, "0")}</span>
              <span className="text-pretty text-sm font-medium leading-6 text-[var(--fin-text)]">{reason}</span>
            </li>
          ))}
          {decision.reasons.length === 0 && (
            <li className="rounded-lg border border-dashed border-[var(--fin-soft-border)] px-4 py-5 text-sm leading-6 text-[var(--fin-muted)]">Decision Agent chưa trả lý do cho hợp đồng này.</li>
          )}
        </ol>
      </section>

      {risk ? (
        <section className="mt-6 border-t border-[var(--fin-soft-border)] pt-5">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-[var(--fin-muted)]">Rule rủi ro của hợp đồng</p>
            <span className="font-mono text-[10px] text-[var(--fin-muted)]">{risk.available ? `${risk.triggeredRules.length} items` : "NO RISK PACK"}</span>
          </div>
          {risk.available ? (
            <div className="mt-3 space-y-2">
              {risk.triggeredRules.map((rule, index) => (
                <article key={`${rule.ruleId}-${index}`} className="rounded-lg border border-red-400/25 bg-red-400/[0.07] p-3.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h4 className="text-sm font-semibold text-red-100">{rule.ruleId}</h4>
                      <p className="mt-1 font-mono text-[9px] uppercase tracking-[0.08em] text-[var(--fin-muted)]">{rule.status.replaceAll("_", " ")}</p>
                    </div>
                    <DecisionRuleStatusBadge status={rule.status} />
                  </div>
                  <p className="mt-3 text-xs leading-5 text-[var(--fin-muted)]">{rule.description}</p>
                </article>
              ))}
              {risk.triggeredRules.length === 0 && (
                <div className="flex items-start gap-3 rounded-lg border border-emerald-400/20 bg-emerald-400/[0.055] p-4">
                  <Check className="mt-0.5 size-4 shrink-0 text-emerald-300" strokeWidth={2} aria-hidden="true" />
                  <div>
                    <p className="text-sm font-semibold text-emerald-100">Không có rủi ro gắn với hợp đồng</p>
                    <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">Các rule scope CONTRACT không ghi nhận rủi ro cho hợp đồng này.</p>
                  </div>
                </div>
              )}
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
