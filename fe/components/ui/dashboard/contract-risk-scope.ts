/**
 * Contract severity versus portfolio severity.
 *
 * A RiskPack keeps the two apart on purpose: `highest_contract_triggered_severity`
 * is what fired on this contract, `highest_portfolio_triggered_severity` is what
 * fired company-wide, `summary.highest_severity` is the max across BOTH, and
 * `overall_risk_level` is left null rather than collapsing them. CON-005 read
 * "Nghiêm trọng" in the approval list while triggering no contract rule at all,
 * because the row fell through to those company-wide fields. Keep the resolution
 * here, where a test can hold it in place.
 */

export type RiskLevel = "low" | "medium" | "high" | "critical";

/** Fields the row is allowed to read for a contract-level verdict. */
export type ContractScopedRisk = {
  highest_contract_triggered_severity?: string | null;
  overall_risk_level?: string | null;
};

/**
 * Returns null for anything off the scale. Defaulting to "low" turned a missing
 * severity into a reassuring badge, which is the worst direction to guess in.
 */
export function normalizeRiskLevel(value?: string | null): RiskLevel | null {
  const normalized = value?.toLowerCase();
  if (normalized === "critical" || normalized === "high" || normalized === "medium" || normalized === "low") {
    return normalized;
  }
  return null;
}

/**
 * The severity of THIS contract, never the portfolio's. A contract with no rule
 * of its own returns null, and the caller shows the portfolio hit separately and
 * labelled — it must not be dressed up as the contract's own severity.
 */
export function resolveRiskLevel(
  decisionLevel?: string | null,
  risk?: ContractScopedRisk | null,
): RiskLevel | null {
  return (
    normalizeRiskLevel(decisionLevel)
    ?? normalizeRiskLevel(risk?.highest_contract_triggered_severity)
    ?? normalizeRiskLevel(risk?.overall_risk_level)
  );
}
