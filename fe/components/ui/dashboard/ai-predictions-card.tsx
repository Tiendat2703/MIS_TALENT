import { Sparkles } from "lucide-react";

import type { PredictionInsight } from "./dashboard-insight-adapters";

const priorityTone: Record<string, string> = {
  CRITICAL: "border-rose-400/30 bg-rose-400/10 text-rose-200",
  HIGH: "border-amber-300/30 bg-amber-300/10 text-amber-100",
  MEDIUM: "border-sky-400/30 bg-sky-400/10 text-sky-200",
  LOW: "border-emerald-400/30 bg-emerald-400/10 text-emerald-200",
};

export function AiPredictionsCard({ prediction }: { prediction: PredictionInsight }) {
  const priority = prediction.reviewPriority?.toUpperCase() ?? null;
  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Sparkles className="size-4 text-emerald-300" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-[var(--fin-text)]">Đề xuất của Decision Agent</h3>
        </div>
        {priority ? (
          <span className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold ${priorityTone[priority] ?? "border-[var(--fin-soft-border)] text-[var(--fin-muted)]"}`}>
            {priority}
          </span>
        ) : null}
      </div>

      <p className="mt-4 text-base font-semibold text-[var(--fin-text)]">
        {prediction.option ? prediction.option.replaceAll("_", " ") : "Chưa có đề xuất"}
      </p>

      <dl className="mt-4 space-y-2 text-[11px]">
        <div className="flex justify-between gap-3"><dt className="text-[var(--fin-muted)]">Trạng thái</dt><dd className="font-semibold text-[var(--fin-text)]">{prediction.status ?? "—"}</dd></div>
        <div className="flex justify-between gap-3"><dt className="text-[var(--fin-muted)]">Loại nhu cầu vốn</dt><dd className="text-[var(--fin-text)]">{prediction.fundingType ? prediction.fundingType.replaceAll("_", " ") : "—"}</dd></div>
        <div className="flex justify-between gap-3"><dt className="text-[var(--fin-muted)]">Điểm đủ điều kiện</dt><dd className="font-mono tabular-nums text-[var(--fin-text)]">{prediction.eligibility === null ? "—" : prediction.eligibility.toFixed(2)}</dd></div>
        {prediction.confidence !== null ? (
          <div className="flex justify-between gap-3"><dt className="text-[var(--fin-muted)]">Độ tin cậy Finance</dt><dd className="font-mono tabular-nums text-[var(--fin-text)]">{prediction.confidence}%</dd></div>
        ) : null}
      </dl>

      {prediction.eligibility !== null ? (
        <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
          <div className={`h-full rounded-full ${prediction.eligibility >= 0.7 ? "bg-emerald-400" : "bg-rose-400"}`} style={{ width: `${Math.min(100, prediction.eligibility * 100)}%` }} />
        </div>
      ) : null}

      {prediction.protectiveCondition ? (
        <p className="mt-4 rounded-lg bg-white/[0.035] p-3 text-[11px] leading-5 text-[var(--fin-muted)]">
          <span className="font-semibold text-[var(--fin-text)]">Điều kiện bảo vệ: </span>
          {prediction.protectiveCondition}
        </p>
      ) : null}
    </section>
  );
}
