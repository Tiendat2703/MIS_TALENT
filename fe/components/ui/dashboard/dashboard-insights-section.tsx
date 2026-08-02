import {
  AiBackingCard,
  AiPredictionsCard,
  BudgetActualsChart,
  BudgetActualsTable,
  BudgetAllocationChart,
  BudgetBreakdownRadar,
  ContingencyUsageChart,
  CreditCasesTable,
  FinancialSummary,
  FundingSourcesChart,
  ProjectOverview,
  ScheduleRiskChart,
  SelectedCategoryDetails,
} from "./index";
import { ChevronDown } from "lucide-react";

import type { DashboardInsights } from "./dashboard-insight-adapters";

/** Analytics panels, all fed from the pipeline context of the selected run. */
export function DashboardInsightsSection({
  insights,
  contractId,
  selectedBankProductId,
}: {
  insights: DashboardInsights;
  contractId?: string;
  selectedBankProductId?: string | null;
}) {
  if (!insights.available) return null;
  return (
    <details className="group mt-4 rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)]/40">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 sm:px-5">
        <span className="text-sm font-semibold text-[var(--fin-text)]">Phân tích danh mục</span>
        <span className="flex items-center gap-2 text-[11px] text-[var(--fin-muted)]">
          13 bảng phân tích từ context
          <ChevronDown className="size-4 transition-transform group-open:rotate-180" aria-hidden="true" />
        </span>
      </summary>
      <div className="space-y-4 p-4 pt-0 sm:p-5 sm:pt-0" aria-label="Phân tích danh mục">
        <FinancialSummary stats={insights.summary} />

        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(18rem,1fr)]">
          <BudgetActualsChart points={insights.monthlyBudget} />
          <ContingencyUsageChart usage={insights.contingency} />
        </div>

        <div className="grid gap-4 xl:grid-cols-2">
          <BudgetActualsTable points={insights.monthlyBudget} />
          <ScheduleRiskChart bars={insights.scheduleRisk} />
        </div>

        <div className="grid gap-4 xl:grid-cols-3">
          <BudgetAllocationChart slices={insights.allocation} />
          <BudgetBreakdownRadar axes={insights.radar} />
          <ProjectOverview phases={insights.phases} contractId={contractId} />
        </div>

        <div className="grid gap-4 xl:grid-cols-2">
          <AiPredictionsCard prediction={insights.prediction} />
          <AiBackingCard reasons={insights.backing} />
        </div>

        <div className="grid gap-4 xl:grid-cols-2">
          <SelectedCategoryDetails categories={insights.categories} />
          <FundingSourcesChart selectedProductId={selectedBankProductId} />
        </div>

        <CreditCasesTable />
      </div>
    </details>
  );
}
