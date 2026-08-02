import type { CategoryDetail } from "./dashboard-insight-adapters";

function money(value: number | null): string {
  if (value === null) return "—";
  const abs = Math.abs(value);
  return abs >= 1_000_000_000
    ? `${(abs / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ ₫`
    : `${Math.round(abs / 1_000_000).toLocaleString("vi-VN")} triệu ₫`;
}

/** Cost lines and invoice buckets behind the headline figures. */
export function SelectedCategoryDetails({ categories }: { categories: CategoryDetail[] }) {
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <h3 className="text-sm font-semibold text-[var(--fin-text)]">Chi tiết theo khoản mục</h3>
      {categories.length === 0 ? (
        <p className="mt-4 text-xs text-[var(--fin-muted)]">Không có khoản mục nào để bóc tách.</p>
      ) : (
        <ul className="mt-4 space-y-3">
          {categories.map((category) => (
            <li key={category.key}>
              <div className="flex items-baseline justify-between gap-3 text-xs">
                <span className="min-w-0 truncate text-[var(--fin-text)]">{category.label}</span>
                <span className="shrink-0 font-mono tabular-nums text-[var(--fin-text)]">{money(category.value)}</span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                <div className="h-full rounded-full bg-emerald-400/70" style={{ width: `${Math.min(100, (category.share ?? 0) * 100)}%` }} />
              </div>
              <p className="mt-1 text-[10px] text-[var(--fin-muted)]">
                {category.share === null ? category.note : `${(category.share * 100).toFixed(1)}% · ${category.note}`}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
