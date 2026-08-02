import type { RadarAxis } from "./dashboard-insight-adapters";

const CENTER = { x: 50, y: 50 };
const RADIUS = 34;

function point(index: number, count: number, ratio: number) {
  const angle = (Math.PI * 2 * index) / count - Math.PI / 2;
  const r = RADIUS * Math.max(0.04, ratio);
  return { x: CENTER.x + Math.cos(angle) * r, y: CENTER.y + Math.sin(angle) * r };
}

function money(value: number): string {
  return value >= 1_000_000_000
    ? `${(value / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ`
    : `${Math.round(value / 1_000_000).toLocaleString("vi-VN")} tr`;
}

/** Cash structure: each axis is one cashflow line summed across the horizon. */
export function BudgetBreakdownRadar({ axes }: { axes: RadarAxis[] }) {
  if (axes.length < 3) {
    return (
      <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
        <h3 className="text-sm font-semibold text-[var(--fin-text)]">Cấu trúc dòng tiền</h3>
        <p className="mt-4 text-xs text-[var(--fin-muted)]">Không đủ dữ liệu dòng tiền để dựng biểu đồ.</p>
      </section>
    );
  }
  const shape = axes.map((axis, index) => point(index, axes.length, axis.ratio));
  const outline = axes.map((_, index) => point(index, axes.length, 1));
  const path = (pts: Array<{ x: number; y: number }>) =>
    `${pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ")} Z`;

  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <h3 className="text-sm font-semibold text-[var(--fin-text)]">Cấu trúc dòng tiền</h3>
      <p className="mt-1 text-[11px] text-[var(--fin-muted)]">Tổng mỗi khoản trên toàn kỳ dự báo, chuẩn hóa theo khoản lớn nhất.</p>
      <div className="mt-4 flex flex-wrap items-center gap-5">
        <svg viewBox="0 0 100 100" className="size-40 shrink-0" role="img" aria-label="Cấu trúc dòng tiền">
          {[0.25, 0.5, 0.75, 1].map((ring) => (
            <path key={ring} d={path(axes.map((_, index) => point(index, axes.length, ring)))} fill="none" stroke="currentColor" className="text-white/10" strokeWidth="0.5" />
          ))}
          {outline.map((p, index) => (
            <line key={index} x1={CENTER.x} y1={CENTER.y} x2={p.x} y2={p.y} stroke="currentColor" className="text-white/10" strokeWidth="0.4" />
          ))}
          <path d={path(shape)} fill="#34d399" fillOpacity="0.22" stroke="#34d399" strokeWidth="1.2" />
          {shape.map((p, index) => <circle key={index} cx={p.x} cy={p.y} r="1.2" fill="#34d399" />)}
        </svg>
        <dl className="min-w-0 flex-1 space-y-1.5 text-[11px]">
          {axes.map((axis) => (
            <div key={axis.key} className="flex justify-between gap-3">
              <dt className="text-[var(--fin-muted)]">{axis.label}</dt>
              <dd className="font-mono tabular-nums text-[var(--fin-text)]">{money(axis.value)}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}
