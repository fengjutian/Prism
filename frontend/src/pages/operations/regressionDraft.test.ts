import {expect, it} from "vitest";
import {parseSuite} from "./evalLibrary";
import type {Batch} from "./evalTrends";
import {regressionCount, regressionDraft} from "./regressionDraft";

const batch: Batch = {
  id: "test-run",
  suite_id: "s",
  agent_id: "a",
  created_at: "2026-01-01",
  status: "passed",
  results: [
    {name: "x", failures: [], model: "private"},
    {name: "y", failures: ["contains"], model: "private"},
  ],
};

it("produces an editable subset without copying batch metadata or tool grants", () => {
  const failed = {name: "y", prompt: "2+2", expect: {contains: ["4"], max_duration_ms: 3000}};
  const raw = regressionDraft(
    {
      name: "original",
      description: "private",
      cases: [
        {name: "x", prompt: "private", expect: {run_status: "succeeded"}},
        {...failed, allow_tools: []},
      ],
    },
    batch,
  );
  expect(parseSuite(raw)).toEqual({name: "regression-test-run", cases: [failed]});
});

it("counts newly failing cases independently of the gate and recovered cases", () => {
  expect(regressionCount(batch, batch)).toBe(0);
  expect(
    regressionCount(batch, {
      ...batch,
      results: [
        {name: "x", failures: ["contains"]},
        {name: "y", failures: []},
      ],
    }),
  ).toBe(1);
});
