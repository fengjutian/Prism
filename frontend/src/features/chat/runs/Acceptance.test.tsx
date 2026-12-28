import {expect, it} from "vitest";
import type {Run, RunEvent} from "../../../types";
import {deliverySummary} from "./RunDelivery";
import {splitDiff} from "./splitDiff";

it("aligns old and new lines with one-sided additions", () => {
  const rows = splitDiff("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-before\n+after\n+extra\n same");
  expect(rows[1]).toMatchObject({left: "-before", right: "+after"});
  expect(rows[2]).toMatchObject({left: "", right: "+extra"});
  expect(rows[3]).toMatchObject({left: " same", right: " same"});
});

it("separates unconfirmed static findings from verified UI steps", () => {
  const events = [
    {type: "feature.audit", payload: {files: 1, issues: [{kind: "button", path: "app.tsx", line: 12}]}},
    {
      type: "feature.flow",
      payload: {
        passed: false,
        checks: [
          {step: 1, passed: true},
          {step: 2, passed: false},
        ],
      },
    },
  ].map((e, i): RunEvent => ({...e, id: String(i), seq: i, run_id: "r", created_at: ""}));
  const text = deliverySummary({status: "succeeded"} as Run, events, []).join("\n");
  expect(text).toContain("1 项待核实");
  expect(text).toContain("app.tsx 第 12 行");
  expect(text).toContain("步骤 1 · 通过");
  expect(text).toContain("步骤 2 · 未通过");
});
