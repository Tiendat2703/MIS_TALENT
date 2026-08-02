import assert from "node:assert/strict";
import test from "node:test";

import {
  normalizeNumericToken,
  numericTokens,
  presentDecisionReason,
} from "../components/ui/dashboard/decision-reason-presentation.ts";

test("normalizes equivalent baseline and Vietnamese-formatted amounts", () => {
  const baseline = numericTokens([
    "4200000000.0 1008000000.0 3100000000.0 1100000000.0",
    "420000000.0 1600000000.0 5040000.0 1002960000.0",
  ]);
  const scenario = [
    "4.200.000.000",
    "1.008.000.000",
    "3.100.000.000",
    "1.100.000.000",
    "420.000.000",
    "1.600.000.000",
    "5.040.000",
    "1.002.960.000",
    "744.000.000",
    "300.000.000",
    "10",
    "20%",
  ];

  assert.deepEqual(
    scenario.map((value) => !baseline.has(normalizeNumericToken(value))),
    [false, false, false, false, false, false, false, false, true, true, true, true],
  );
});

test("presents raw amounts and technical date fields in business language", () => {
  assert.equal(
    presentDecisionReason(
      "RR-007 chỉ phản ánh thiếu reference_date; giá trị 4200000000.0, biên 20%.",
    ),
    "RR-007 chỉ phản ánh chưa có mốc ngày đối chiếu tiến độ; giá trị 4.200.000.000 VND, biên 20%.",
  );
  assert.equal(
    presentDecisionReason("Đáy tiền mặt giảm -300000000.0."),
    "Đáy tiền mặt giảm -300.000.000 VND.",
  );
});
