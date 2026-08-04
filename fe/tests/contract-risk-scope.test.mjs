import assert from "node:assert/strict";
import test from "node:test";

import {
  normalizeRiskLevel,
  resolveRiskLevel,
} from "../components/ui/dashboard/contract-risk-scope.ts";

// The real CON-005 pack from session 151: two TRIGGERED rules, both at PORTFOLIO
// scope (RR-001 CRITICAL on bank transactions, RR-002 HIGH from 09_CASHFLOW), and
// nothing of its own. The approval row showed "Nghiêm trọng" for this.
const CON_005_RISK = {
  overall_risk_level: null,
  risk_assessment_status: "COMPLETE",
  review_priority: "CRITICAL",
  triggered_rule_ids: ["RR-001", "RR-002"],
  contract_triggered_rule_ids: [],
  portfolio_triggered_rule_ids: ["RR-001", "RR-002"],
  highest_contract_triggered_severity: null,
  highest_portfolio_triggered_severity: "CRITICAL",
  highest_severity: "CRITICAL",
};

test("a contract with no rule of its own has no contract severity", () => {
  assert.equal(resolveRiskLevel(null, CON_005_RISK), null);
});

test("portfolio severity never becomes the contract's own", () => {
  for (const field of [
    "highest_severity",
    "highest_portfolio_triggered_severity",
    "review_priority",
  ]) {
    assert.equal(
      resolveRiskLevel(null, { [field]: "CRITICAL" }),
      null,
      `${field} is company-wide and must not decide the contract badge`,
    );
  }
});

test("the contract's own severity is used, and the decision outranks it", () => {
  // CON-004 of session 147: MEDIUM on the contract, CRITICAL across the portfolio.
  assert.equal(
    resolveRiskLevel(null, {
      highest_contract_triggered_severity: "MEDIUM",
      highest_portfolio_triggered_severity: "CRITICAL",
      highest_severity: "CRITICAL",
    }),
    "medium",
  );
  assert.equal(
    resolveRiskLevel("HIGH", { highest_contract_triggered_severity: "MEDIUM" }),
    "high",
  );
  assert.equal(resolveRiskLevel(null, { overall_risk_level: "LOW" }), "low");
});

test("an unknown severity stays unknown instead of reading as low", () => {
  for (const value of [null, undefined, "", "UNKNOWN", "none", "NONE"]) {
    assert.equal(normalizeRiskLevel(value), null);
  }
  assert.equal(normalizeRiskLevel("Critical"), "critical");
});
