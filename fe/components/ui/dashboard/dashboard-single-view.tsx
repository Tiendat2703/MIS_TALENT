import type { ReactNode } from "react";

import { formatMetricValue, metricDelta } from "./scenario-dashboard-adapters";
import {
  ApprovalMethodMismatch,
  BankGateScenarioNote,
  BusinessMetrics,
  CashflowChart,
  ScenarioSymbolicApproval,
  DecisionCard,
  EmptyScenarioPanel,
  HumanGateCard,
  RiskAnalysisCard,
} from "./scenario-dashboard-components";
import type { ApprovalChange, ScenarioDashboardModel } from "./scenario-dashboard-types";

export function DashboardSingleView({
  model,
  baseline,
  bankGate,
  scenarioBankGate,
  approvalChange,
  decisionIdentitySlot,
  decisionInfoSlot,
  decisionActionsSlot,
  unavailableMessage,
}: {
  model: ScenarioDashboardModel;
  baseline?: ScenarioDashboardModel | null;
  bankGate?: ReactNode;
  scenarioBankGate?: ReactNode;
  approvalChange?: ApprovalChange | null;
  decisionIdentitySlot?: ReactNode;
  decisionInfoSlot?: ReactNode;
  decisionActionsSlot?: ReactNode;
  unavailableMessage?: string | null;
}) {
  if (!model.available) {
    return (
      <EmptyScenarioPanel
        message={unavailableMessage
          ?? `${model.label} pack không có dữ liệu cho ${model.contractId}.`}
      />
    );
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
        <HumanGateCard
          gate={model.humanGate}
          precheckSlot={model.label === "After" ? (
            scenarioBankGate ?? <BankGateScenarioNote approval={approvalChange} />
          ) : (
            <>
              {bankGate}
              <ApprovalMethodMismatch approval={approvalChange} tone="before" />
            </>
          )}
        />
        <DecisionCard
          decision={model.decision}
          baselineReasons={model.label === "After" ? baseline?.decision.reasons : undefined}
          baselineRisk={model.label === "After" ? baseline?.risk : undefined}
          risk={model.risk}
          identitySlot={decisionIdentitySlot}
          infoSlot={decisionInfoSlot}
          actionsSlot={model.label === "After" ? <ScenarioSymbolicApproval key={model.contractId} /> : decisionActionsSlot}
        />
      </div>
      {model.summary ? <p className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 text-xs leading-6 text-[var(--fin-muted)]"><span className="font-semibold text-[var(--fin-text)]">Deterministic summary:</span> {model.summary}</p> : null}
    </div>
  );
}
