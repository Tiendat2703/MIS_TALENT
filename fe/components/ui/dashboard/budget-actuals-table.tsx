import type { MonthlyBudgetPoint } from "./dashboard-insight-adapters";

function money(value: number | null): string {
  if (value === null) return "—";
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (abs >= 1_000_000_000) return `${sign}${(abs / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ`;
  return `${sign}${Math.round(abs / 1_000_000).toLocaleString("vi-VN")} tr`;
}

export function BudgetActualsTable({ points }: { points: MonthlyBudgetPoint[] }) {
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <h3 className="text-sm font-semibold text-[var(--fin-text)]">Chênh lệch kế hoạch và thực chi</h3>
      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[26rem] text-right font-mono text-[11px] tabular-nums">
          <thead className="text-[10px] uppercase tracking-[0.08em] text-[var(--fin-muted)]">
            <tr>
              <th scope="col" className="pb-2 text-left font-medium">Tháng</th>
              <th scope="col" className="pb-2 font-medium">Kế hoạch</th>
              <th scope="col" className="pb-2 font-medium">Thực chi</th>
              <th scope="col" className="pb-2 font-medium">Chênh lệch</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.month} className="border-t border-[var(--fin-soft-border)]/60">
                <td className="py-1.5 text-left text-[var(--fin-muted)]">{point.month}</td>
                <td className="py-1.5 text-[var(--fin-text)]">{money(point.planned)}</td>
                <td className="py-1.5 text-[var(--fin-text)]">{money(point.actual)}</td>
                <td className={`py-1.5 font-semibold ${(point.variance ?? 0) > 0 ? "text-rose-300" : "text-emerald-300"}`}>
                  {money(point.variance)}
                  {point.variancePct === null ? "" : ` (${(point.variancePct * 100).toFixed(1)}%)`}
                </td>
              </tr>
            ))}
            {points.length === 0 ? (
              <tr><td colSpan={4} className="py-4 text-center text-[var(--fin-muted)]">Không có dữ liệu dòng tiền.</td></tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}
