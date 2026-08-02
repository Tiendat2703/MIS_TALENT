import { ShieldCheck } from "lucide-react";

import type { BackingReason } from "./dashboard-insight-adapters";

/** The reasons and required actions the Decision Agent recorded for its call. */
export function AiBackingCard({ reasons }: { reasons: BackingReason[] }) {
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex items-center gap-2">
        <ShieldCheck className="size-4 text-emerald-300" aria-hidden="true" />
        <h3 className="text-sm font-semibold text-[var(--fin-text)]">Cơ sở của đề xuất</h3>
      </div>
      {reasons.length === 0 ? (
        <p className="mt-4 text-xs text-[var(--fin-muted)]">DecisionPack chưa ghi lý do hoặc hành động yêu cầu.</p>
      ) : (
        <ol className="mt-4 space-y-2.5">
          {reasons.map((reason, index) => (
            <li key={reason.key} className="flex gap-3">
              <span className="mt-0.5 grid size-5 shrink-0 place-items-center rounded-md bg-emerald-400/10 font-mono text-[10px] font-semibold text-emerald-300">
                {index + 1}
              </span>
              <div className="min-w-0">
                <p className="text-[11px] leading-5 text-[var(--fin-text)]">{reason.text}</p>
                <p className="mt-0.5 text-[10px] text-[var(--fin-muted)]">{reason.source}</p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
