import { Columns2, GitCompareArrows, History, LoaderCircle } from "lucide-react";

import type { CrisisScenarioSummary, DashboardViewMode } from "./scenario-dashboard-types";

const modes: Array<{ value: DashboardViewMode; label: string; icon: typeof History }> = [
  { value: "before", label: "Before", icon: History },
  { value: "after", label: "After", icon: Columns2 },
  { value: "compare", label: "Compare", icon: GitCompareArrows },
];

export function DashboardViewSwitcher({
  mode,
  scenarios,
  scenarioId,
  afterEnabled,
  loading,
  error,
  onModeChange,
  onScenarioChange,
}: {
  mode: DashboardViewMode;
  scenarios: CrisisScenarioSummary[];
  scenarioId: string;
  afterEnabled: boolean;
  loading: boolean;
  error: string;
  onModeChange: (mode: DashboardViewMode) => void;
  onScenarioChange: (scenarioId: string) => void;
}) {
  return (
    <section className="my-6 rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-emerald-300">Scenario workspace</p>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.025em] text-[var(--fin-text)]">Before / After analysis</h2>
          <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">Before và After dùng dashboard đơn; Compare dùng dashboard đôi.</p>
        </div>
        <label className="block min-w-0 lg:w-[25rem]">
          <span className="mb-1.5 block text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--fin-muted)]">Crisis scenario</span>
          <span className="relative block">
            <select value={scenarioId} onChange={(event) => onScenarioChange(event.target.value)} disabled={loading || !scenarios.length} className="min-h-10 w-full appearance-none rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-bg)] px-3 pr-9 text-xs text-[var(--fin-text)] outline-none focus:border-emerald-400/35 focus:ring-2 focus:ring-emerald-400/10 disabled:opacity-60">
              {!scenarios.length ? <option value="">Không có scenario</option> : null}
              {/* A value matching no option makes the browser display the first
                  one, so the empty state needs an option of its own. */}
              {scenarios.length && !scenarios.some((item) => item.scenario_id === scenarioId)
                ? <option value="">Chưa chọn scenario</option>
                : null}
              {scenarios.map((scenario) => <option key={scenario.scenario_id} value={scenario.scenario_id}>{scenario.scenario_id} · {scenario.status ?? "UNKNOWN"}</option>)}
            </select>
            {loading ? <LoaderCircle className="absolute right-3 top-1/2 size-4 -translate-y-1/2 animate-spin text-emerald-300" aria-hidden="true" /> : null}
          </span>
        </label>
      </div>
      <div className="mt-4 grid grid-cols-3 gap-1 rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-bg)] p-1" role="tablist" aria-label="Dashboard view mode">
        {modes.map((item) => {
          const Icon = item.icon;
          // Always clickable: the view itself reports which Crisis Card column
          // is still empty, which is more useful than a disabled tab.
          const incomplete = item.value !== "before" && !afterEnabled;
          return <button key={item.value} type="button" role="tab" aria-selected={mode === item.value} title={incomplete ? "Scenario chưa đủ dữ liệu; mở để xem còn thiếu cột nào" : undefined} onClick={() => onModeChange(item.value)} className={`inline-flex min-h-10 items-center justify-center gap-2 rounded-md px-3 text-xs font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/60 ${incomplete && mode !== item.value ? "opacity-60" : ""} ${mode === item.value ? "bg-emerald-300 text-[#07110c]" : "text-[var(--fin-muted)] hover:bg-white/[0.05] hover:text-[var(--fin-text)]"}`}><Icon className="size-3.5" aria-hidden="true" />{item.label}</button>;
        })}
      </div>
      {error ? <p className="mt-3 text-xs text-rose-300" role="alert">{error}</p> : null}
    </section>
  );
}
