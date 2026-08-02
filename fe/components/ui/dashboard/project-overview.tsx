import { Activity } from "lucide-react";

import type { OverviewPhase } from "./dashboard-insight-adapters";

const toneBar: Record<OverviewPhase["tone"], string> = {
  done: "bg-emerald-400",
  active: "bg-sky-400",
  idle: "bg-zinc-500",
  risk: "bg-rose-400",
};

export function ProjectOverview({ phases, contractId }: { phases: OverviewPhase[]; contractId?: string }) {
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Activity className="size-4 text-emerald-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-[var(--fin-text)]">Tiến độ hợp đồng</h3>
        </div>
        {contractId ? <span className="font-mono text-[11px] text-[var(--fin-muted)]">{contractId}</span> : null}
      </div>
      <ul className="mt-4 space-y-3.5">
        {phases.map((phase) => (
          <li key={phase.key}>
            <div className="flex items-baseline justify-between gap-3 text-xs">
              <span className="font-medium text-[var(--fin-text)]">{phase.label}</span>
              <span className="font-mono tabular-nums text-[var(--fin-muted)]">{phase.progress}%</span>
            </div>
            <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
              <div className={`h-full rounded-full ${toneBar[phase.tone]}`} style={{ width: `${Math.min(100, Math.max(0, phase.progress))}%` }} />
            </div>
            <p className="mt-1 text-[10px] text-[var(--fin-muted)]">{phase.note}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
