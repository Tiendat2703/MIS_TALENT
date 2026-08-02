import { CircleDollarSign } from "lucide-react";

import type { SummaryStat } from "./dashboard-insight-adapters";

function render(stat: SummaryStat): string {
  if (stat.value === null) return "—";
  if (stat.format === "percent") {
    return new Intl.NumberFormat("vi-VN", { style: "percent", maximumFractionDigits: 2 }).format(stat.value);
  }
  if (stat.format === "number") return new Intl.NumberFormat("vi-VN").format(stat.value);
  const abs = Math.abs(stat.value);
  const sign = stat.value < 0 ? "-" : "";
  if (abs >= 1_000_000_000) return `${sign}${(abs / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ ₫`;
  if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 0 })} triệu ₫`;
  return `${sign}${abs.toLocaleString("vi-VN")} ₫`;
}

export function FinancialSummary({ stats }: { stats: SummaryStat[] }) {
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex items-center gap-2">
        <CircleDollarSign className="size-4 text-emerald-300" aria-hidden="true" />
        <h3 className="text-sm font-semibold text-[var(--fin-text)]">Tổng quan tài chính</h3>
      </div>
      <dl className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {stats.map((stat) => (
          <div key={stat.key} className="rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-bg)] p-3">
            <dt className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--fin-muted)]">{stat.label}</dt>
            <dd className={`mt-2 font-mono text-base font-semibold tabular-nums ${stat.value !== null && stat.value < 0 ? "text-rose-300" : "text-[var(--fin-text)]"}`}>
              {render(stat)}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
