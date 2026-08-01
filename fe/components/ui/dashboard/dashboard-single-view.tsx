import type { ReactNode } from "react";

import { formatMetricValue, metricDelta } from "./scenario-dashboard-adapters";
import {
  BankGateScenarioNote,
  BusinessMetrics,
  CashflowChart,
  DecisionActionsScenarioNote,
  DecisionCard,
  EmptyScenarioPanel,
  HumanGateCard,
  RiskAnalysisCard,
} from "./scenario-dashboard-components";
import type { ScenarioDashboardModel } from "./scenario-dashboard-types";

export function DashboardSingleView({
  model,
  baseline,
  bankGate,
  decisionIdentitySlot,
  decisionInfoSlot,
  decisionActionsSlot,
}: {
  model: ScenarioDashboardModel;
  baseline?: ScenarioDashboardModel | null;
  bankGate?: ReactNode;
  decisionIdentitySlot?: ReactNode;
  decisionInfoSlot?: ReactNode;
  decisionActionsSlot?: ReactNode;
}) {
  if (!model.available) {
    return <EmptyScenarioPanel message={`${model.label} pack không có dữ liệu cho ${model.contractId}.`} />;
  }
  const deltas = new Map<string, string>();
  if (model.label === "After" && baseline) {
    model.metrics.forEach((afterMetric) => {
      const beforeMetric = baseline.metrics.find((item) => item.key === afterMetric.key);
      if (!beforeMetric) return;
      const value = metricDelta(beforeMetric, afterMetric);
      if (value === null || value === 0) return;
      deltas.set(afterMetric.key, `${value > 0 ? "+" : ""}${formatMetricValue({ ...afterMetric, value })}`);
    });
  }

  return (
    <div className="space-y-4">
      <BusinessMetrics metrics={model.metrics} deltas={deltas} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(20rem,.65fr)]">
        <CashflowChart points={model.cashflow} title={`${model.label} cashflow`} tone={model.label === "After" ? "after" : "before"} />
        <RiskAnalysisCard risk={model.risk} />
      </div>
      <div className="space-y-4">
        <HumanGateCard gate={model.humanGate} precheckSlot={model.label === "After" ? <BankGateScenarioNote /> : bankGate} />
        <DecisionCard
          decision={model.decision}
          risk={model.risk}
          identitySlot={decisionIdentitySlot}
          infoSlot={decisionInfoSlot}
          actionsSlot={model.label === "After" ? <DecisionActionsScenarioNote /> : decisionActionsSlot}
        />
      </div>
      {model.summary ? <p className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 text-xs leading-6 text-[var(--fin-muted)]"><span className="font-semibold text-[var(--fin-text)]">Deterministic summary:</span> {model.summary}</p> : null}
    </div>
  );
}
