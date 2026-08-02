import type { ContingencyUsage } from "./dashboard-insight-adapters";

function money(value: number | null): string {
  if (value === null) return "—";
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  return abs >= 1_000_000_000
    ? `${sign}${(abs / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ ₫`
    : `${sign}${Math.round(abs / 1_000_000).toLocaleString("vi-VN")} triệu ₫`;
}

/** How far the reserve shortfall runs past the minimum the portfolio must hold. */
export function ContingencyUsageChart({ usage }: { usage: ContingencyUsage }) {
  const ratio = usage.usedRatio ?? 0;
  const pct = Math.min(ratio, 2) / 2;
  const circumference = 2 * Math.PI * 42;
  const tone = ratio >= 1 ? "#f43f5e" : ratio >= 0.6 ? "#fbbf24" : "#34d399";

  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <h3 className="text-sm font-semibold text-[var(--fin-text)]">Mức thiếu hụt dự trữ</h3>
      <div className="mt-4 flex items-center gap-5">
        <svg viewBox="0 0 100 100" className="size-28 shrink-0 -rotate-90" role="img" aria-label={`Thiếu hụt bằng ${(ratio * 100).toFixed(0)}% mức dự trữ tối thiểu`}>
          <circle cx="50" cy="50" r="42" fill="none" stroke="currentColor" className="text-white/10" strokeWidth="9" />
          <circle cx="50" cy="50" r="42" fill="none" stroke={tone} strokeWidth="9" strokeLinecap="round" strokeDasharray={`${circumference * pct} ${circumference}`} />
        </svg>
        <div className="min-w-0">
          <p className="font-mono text-2xl font-semibold tabular-nums" style={{ color: tone }}>
            {usage.usedRatio === null ? "—" : `${(ratio * 100).toFixed(0)}%`}
          </p>
          <p className="mt-1 text-[11px] leading-5 text-[var(--fin-muted)]">
            Thiếu hụt {money(usage.reserveGap)} trên mức dự trữ tối thiểu {money(usage.reserveMinimum)}.
          </p>
        </div>
      </div>
      <dl className="mt-4 space-y-2 text-[11px]">
        <div className="flex justify-between gap-3">
          <dt className="text-[var(--fin-muted)]">Tháng dưới ngưỡng dự trữ</dt>
          <dd className="font-mono tabular-nums text-amber-300">{usage.monthsBelowReserve.length}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-[var(--fin-muted)]">Tháng âm tiền mặt</dt>
          <dd className="font-mono tabular-nums text-rose-300">{usage.negativeMonths.length}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-[var(--fin-muted)]">Tháng thấp nhất</dt>
          <dd className="font-mono text-[var(--fin-text)]">{usage.lowestMonth ?? "—"}</dd>
        </div>
      </dl>
    </section>
  );
}
