import type { ScheduleRiskBar } from "./dashboard-insight-adapters";

/** Orders grouped by the month they fall due, split by delivery status. */
export function ScheduleRiskChart({ bars }: { bars: ScheduleRiskBar[] }) {
  const peak = Math.max(...bars.map((bar) => bar.total), 1);
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--fin-text)]">Rủi ro tiến độ giao hàng</h3>
          <p className="mt-1 text-[11px] text-[var(--fin-muted)]">Đơn hàng toàn danh mục theo tháng đến hạn.</p>
        </div>
        <div className="flex gap-3 text-[10px] text-[var(--fin-muted)]">
          <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-sm bg-rose-400" />Cần theo dõi</span>
          <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-sm bg-emerald-400" />Đúng tiến độ</span>
        </div>
      </div>

      {bars.length === 0 ? (
        <p className="mt-6 text-xs text-[var(--fin-muted)]">Baseline không có đơn hàng nào có ngày đến hạn.</p>
      ) : (
        <>
          <div className="mt-5 grid h-40 items-end gap-2" style={{ gridTemplateColumns: `repeat(${bars.length}, minmax(0, 1fr))` }}>
            {bars.map((bar) => (
              <div key={bar.month} className="flex h-full flex-col justify-end" title={`${bar.month}: ${bar.total} đơn`}>
                <span className="w-full rounded-t-[3px] bg-rose-400" style={{ height: `${(bar.atRisk / peak) * 100}%` }} />
                <span className="w-full bg-emerald-400" style={{ height: `${(bar.onTrack / peak) * 100}%` }} />
              </div>
            ))}
          </div>
          <div className="mt-1 grid font-mono text-[9px] text-[var(--fin-muted)]" style={{ gridTemplateColumns: `repeat(${bars.length}, minmax(0, 1fr))` }}>
            {bars.map((bar) => <span key={bar.month} className="truncate text-center">{bar.month.slice(2)}</span>)}
          </div>
        </>
      )}
    </section>
  );
}
