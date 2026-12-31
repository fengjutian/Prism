import {expect, it} from "vitest";
import type {UsageOverview} from "../../../types";
import {evaluationSeries, type Job, toolTotals, usageTotals} from "./dashboardMetrics";

it("distinguishes missing usage and cost from genuine zeros", () => {
  const input = {
    succeeded: 0,
    failed: 0,
    running: 3,
    prompt_tokens: 0,
    completion_tokens: 0,
    cost_micros: 0,
    runs_with_usage: 0,
    runs_with_cost: 0,
  } as UsageOverview;
  expect(usageTotals(input)).toEqual({rate: null, tokens: null, cost: null});
  expect(usageTotals({...input, runs_with_usage: 1, runs_with_cost: 1})).toEqual({
    rate: null,
    tokens: 0,
    cost: 0,
  });
  expect(
    usageTotals({
      ...input,
      succeeded: 1,
      failed: 3,
      runs_with_usage: 2,
      runs_with_cost: 1,
      cost_micros: 1,
      prompt_tokens: 9,
      completion_tokens: 12,
    }),
  ).toEqual({rate: 25, tokens: 21, cost: 0.000001});
});

it("weights MCP reliability by calls, not services", () => {
  expect(toolTotals([]).rate).toBeNull();
  expect(
    toolTotals([
      {total: 1, failed: 1},
      {total: 99, failed: 0},
    ]),
  ).toEqual({total: 100, failed: 1, rate: 99});
});

it("compares only complete batches for the same target in reverse submission order", () => {
  const sample: Job = {
    id: "a",
    agent_id: "agent",
    suite_id: "suite",
    threshold: 50,
    status: "passed",
    created_at: "2026-01-01",
    results: [
      {name: "ok", failures: []},
      {name: "miss", failures: ["contains"]},
    ],
  };
  const rows = evaluationSeries(
    [
      sample,
      {...sample, id: "b", created_at: "2026-01-02", threshold: 90, status: "failed"},
      {...sample, status: "cancelled"},
      {...sample, agent_id: "other"},
      {...sample, suite_id: "other"},
      {...sample, results: sample.results.slice(1)},
      {...sample, results: [sample.results[0], {name: "miss", failures: ["execution"]}]},
    ],
    sample,
    2,
  );
  expect(rows.map((r) => [r.id, r.rate, r.threshold])).toEqual([
    ["b", 50, 90],
    ["a", 50, 50],
  ]);
});
