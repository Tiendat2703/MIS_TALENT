import { ArrowRight, GitCompareArrows } from "lucide-react";
import type { ReactNode } from "react";

import {
  deterministicComparisonSummary,
  formatMetricValue,
  metricDelta,
} from "./scenario-dashboard-adapters";
import { ScenarioAnalysisPanel } from "./scenario-analysis-panel";
import {
  ApprovalMethodMismatch,
  AssumptionTransition,
  BankGateScenarioNote,
  CashflowChart,
  ScenarioSymbolicApproval,
  DecisionCard,
  DecisionTransition,
  EmptyScenarioPanel,
  HumanGateCard,
  RiskChangePanel,
} from "./scenario-dashboard-components";
import type {
  ApprovalChange,
  CrisisChangeAudit,
  ScenarioDashboardModel,
} from "./scenario-dashboard-types";

export function DashboardCompareView({
  before,
  after,
  changes,
  bankGate,
  scenarioBankGate,
  approvalChange,
  decisionIdentitySlot,
  decisionInfoSlot,
  decisionActionsSlot,
  unavailableMessage,
  runId,
}: {
  before: ScenarioDashboardModel;
  after: ScenarioDashboardModel;
  changes: CrisisChangeAudit[];
  bankGate?: ReactNode;
  scenarioBankGate?: ReactNode;
  approvalChange?: ApprovalChange | null;
  decisionIdentitySlot?: ReactNode;
  decisionInfoSlot?: ReactNode;
  decisionActionsSlot?: ReactNode;
  unavailableMessage?: string | null;
  /** Session the compared packs belong to; the analysis is fetched against it. */
  runId?: number | null;
}) {
  if (!before.available || !after.available) {
    return (
      <EmptyScenarioPanel
        message={unavailableMessage
          ?? "Compare cần đồng thời baseline pack và scenario pack hoàn chỉnh."}
      />
    );
  }
  return (
    <div className="space-y-4">
      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="Business result comparison">
        {before.metrics.map((beforeMetric) => {
          const afterMetric = after.metrics.find((item) => item.key === beforeMetric.key) ?? beforeMetric;
          const delta = metricDelta(beforeMetric, afterMetric);
          return (
            <article key={beforeMetric.key} className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4">
              <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--fin-muted)]">{beforeMetric.label}</p>
              <div className="mt-3 flex items-center gap-2 font-mono text-sm font-semibold">
                <span className="text-sky-300">{formatMetricValue(beforeMetric)}</span><ArrowRight className="size-3 text-[var(--fin-muted)]" /><span className="text-orange-300">{formatMetricValue(afterMetric)}</span>
              </div>
              <p className="mt-2 text-[10px] text-[var(--fin-muted)]">Delta: {delta === null ? "—" : `${delta > 0 ? "+" : ""}${formatMetricValue({ ...afterMetric, value: delta })}`}</p>
            </article>
          );
        })}
      </section>
      <DecisionTransition before={before.decision} after={after.decision} />
      <section className="grid gap-4 lg:grid-cols-[minmax(0,1.6fr)_minmax(15rem,1fr)]">
        <CashflowChart points={before.cashflow} secondaryPoints={after.cashflow} title="Cashflow comparison chart" />
        <RiskChangePanel before={before.risk} after={after.risk} />
      </section>
      <section className="grid gap-4 xl:grid-cols-2"><HumanGateCard
          gate={before.humanGate}
          tone="before"
          precheckSlot={<>{bankGate}<ApprovalMethodMismatch approval={approvalChange} tone="before" /></>}
        />
        <HumanGateCard
          gate={after.humanGate}
          tone="after"
          precheckSlot={scenarioBankGate ?? <BankGateScenarioNote approval={approvalChange} />}
        /></section>
      {/* Immediately above the two Decision Cards: it states what those two
          recommendations rest on, so it should be read just before them. */}
      <AssumptionTransition before={before.risk} after={after.risk} />
      <section className="grid gap-4 xl:grid-cols-2">
        <DecisionCard
          decision={before.decision}
          risk={before.risk}
          tone="before"
          identitySlot={decisionIdentitySlot}
          infoSlot={decisionInfoSlot}
          actionsSlot={decisionActionsSlot}
          showAssumptions={false}
        />
        <DecisionCard
          decision={after.decision}
          baselineReasons={before.decision.reasons}
          baselineRisk={before.risk}
          risk={after.risk}
          tone="after"
          identitySlot={decisionIdentitySlot}
          infoSlot={decisionInfoSlot}
          actionsSlot={<ScenarioSymbolicApproval key={after.contractId} />}
          showAssumptions={false}
        />
      </section>
      {/* Directly under the two Decision Cards and as wide as both, because it
          explains the difference between them. Compare view only: there is no
          before and after to reason about anywhere else. */}
      <ScenarioAnalysisPanel runId={runId ?? null} contractId={after.contractId} />
      <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
        <div className="flex items-center gap-2 text-emerald-300"><GitCompareArrows className="size-4" /><p className="text-[10px] font-semibold uppercase tracking-[0.11em]">Field-level audit</p></div>
        {changes.length ? (
          <div className="mt-4 overflow-x-auto"><table className="w-full min-w-[42rem] text-left text-xs"><thead className="text-[10px] uppercase tracking-[0.08em] text-[var(--fin-muted)]"><tr><th className="pb-3">Trường</th><th className="pb-3 text-sky-300">Before</th><th className="pb-3 text-orange-300">After</th><th className="pb-3">Thao tác</th></tr></thead><tbody>{changes.map((change, index) => <tr key={change.audit_id ?? `${change.target_record_id}-${index}`} className="border-t border-[var(--fin-soft-border)]"><td className="py-3 pr-4 font-medium">{change.business_field || change.target_column || change.crisis_field || "—"}</td><td className="py-3 pr-4 font-mono text-sky-300">{String(change.before_value ?? "—")}</td><td className="py-3 pr-4 font-mono text-orange-300">{String(change.after_value ?? "—")}</td><td className="py-3 text-[var(--fin-muted)]">{change.operation ?? "—"}</td></tr>)}</tbody></table></div>
        ) : <p className="mt-3 text-xs text-[var(--fin-muted)]">Scenario chưa có field-level audit.</p>}
        <p className="mt-4 rounded-lg bg-white/[0.035] p-3 text-xs leading-6 text-[var(--fin-muted)]"><span className="font-semibold text-[var(--fin-text)]">Analyst deterministic summary:</span> {deterministicComparisonSummary(before, after, changes)}</p>
      </section>
    </div>
  );
}
