import type { MonthlyBudgetPoint } from "./dashboard-insight-adapters";

function compact(value: number | null): string {
  if (value === null) return "—";
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (abs >= 1_000_000_000) return `${sign}${(abs / 1_000_000_000).toFixed(2)} tỷ`;
  return `${sign}${Math.round(abs / 1_000_000)} tr`;
}

/** Planned outflow versus what direct cost plus opex actually consumes. */
export function BudgetActualsChart({ points }: { points: MonthlyBudgetPoint[] }) {
  const peak = Math.max(
    ...points.flatMap((point) => [point.planned ?? 0, point.actual ?? 0]),
    1,
  );
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--fin-text)]">Kế hoạch chi so với thực chi</h3>
          <p className="mt-1 text-[11px] text-[var(--fin-muted)]">Dòng tiền ra dự kiến so với chi phí trực tiếp cộng vận hành.</p>
        </div>
        <div className="flex gap-3 text-[10px] text-[var(--fin-muted)]">
          <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-sm bg-zinc-500" />Kế hoạch</span>
          <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-sm bg-emerald-400" />Thực chi</span>
        </div>
      </div>

      {points.length === 0 ? (
        <p className="mt-6 text-xs text-[var(--fin-muted)]">Baseline không có chuỗi dòng tiền theo tháng.</p>
      ) : (
        <>
          <div className="mt-5 grid h-44 items-end gap-2" style={{ gridTemplateColumns: `repeat(${points.length}, minmax(0, 1fr))` }}>
            {points.map((point) => (
              <div key={point.month} className="flex h-full items-end justify-center gap-1">
                <span className="w-1/3 rounded-t-[3px] bg-zinc-500" style={{ height: `${((point.planned ?? 0) / peak) * 100}%` }} title={`Kế hoạch ${compact(point.planned)}`} />
                <span className={`w-1/3 rounded-t-[3px] ${(point.variance ?? 0) > 0 ? "bg-rose-400" : "bg-emerald-400"}`} style={{ height: `${((point.actual ?? 0) / peak) * 100}%` }} title={`Thực chi ${compact(point.actual)}`} />
              </div>
            ))}
          </div>
          <div className="mt-1 grid font-mono text-[9px] text-[var(--fin-muted)]" style={{ gridTemplateColumns: `repeat(${points.length}, minmax(0, 1fr))` }}>
            {points.map((point) => <span key={point.month} className="truncate text-center">{point.month.slice(2)}</span>)}
          </div>
          <p className="mt-3 text-[10px] leading-4 text-[var(--fin-muted)]">Cột đỏ là tháng thực chi vượt kế hoạch.</p>
        </>
      )}
    </section>
  );
}
