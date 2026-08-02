import type { AllocationSlice } from "./dashboard-insight-adapters";

const toneColor: Record<AllocationSlice["tone"], string> = {
  cost: "#f87171",
  margin: "#34d399",
  unallocated: "#a1a1aa",
};

function money(value: number): string {
  return value >= 1_000_000_000
    ? `${(value / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ ₫`
    : `${Math.round(value / 1_000_000).toLocaleString("vi-VN")} triệu ₫`;
}

/** How the contract value splits into order cost, margin and the unallocated remainder. */
export function BudgetAllocationChart({ slices }: { slices: AllocationSlice[] }) {
  const total = slices.reduce((sum, slice) => sum + slice.value, 0);
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <h3 className="text-sm font-semibold text-[var(--fin-text)]">Phân bổ giá trị hợp đồng</h3>
      {total <= 0 ? (
        <p className="mt-5 text-xs text-[var(--fin-muted)]">Chưa có số phân bổ đơn hàng.</p>
      ) : (
        <>
          <div className="mt-5 flex h-3 overflow-hidden rounded-full">
            {slices.map((slice) => (
              <span key={slice.key} style={{ width: `${(slice.value / total) * 100}%`, backgroundColor: toneColor[slice.tone] }} title={`${slice.label}: ${money(slice.value)}`} />
            ))}
          </div>
          <dl className="mt-4 space-y-2.5">
            {slices.map((slice) => (
              <div key={slice.key} className="flex items-center justify-between gap-3 text-xs">
                <dt className="flex items-center gap-2 text-[var(--fin-muted)]">
                  <span className="size-2 rounded-sm" style={{ backgroundColor: toneColor[slice.tone] }} />
                  {slice.label}
                </dt>
                <dd className="font-mono tabular-nums text-[var(--fin-text)]">
                  {money(slice.value)}
                  <span className="ml-2 text-[var(--fin-muted)]">{((slice.value / total) * 100).toFixed(1)}%</span>
                </dd>
              </div>
            ))}
          </dl>
        </>
      )}
    </section>
  );
}
