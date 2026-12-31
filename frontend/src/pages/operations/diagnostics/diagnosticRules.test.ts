import {expect, it} from "vitest";
import type {Run, RunEvent, UsageBucket} from "../../../types";
import {costSignal, repeatedTools, unusualRuns} from "./diagnosticRules";

const run = {
  id: "r",
  model: "m",
  agent_id: "a",
  status: "succeeded",
  started_at: "2026-01-01T00:00:00Z",
  finished_at: "2026-01-01T00:00:12Z",
  prompt_tokens: 6000,
} as Run;
const peers = Array.from({length: 4}, (_, i) => ({
  ...run,
  id: String(i),
  finished_at: "2026-01-01T00:00:04Z",
  prompt_tokens: 2000,
}));

it("excludes the candidate, mismatched models and unsuccessful peers", () => {
  for (const kind of ["duration", "input"] as const) {
    expect(unusualRuns([run, ...peers], kind)).toHaveLength(1);
    for (const changed of [
      {status: "failed"},
      {model: "b"},
      {agent_id: "b"},
      {prompt_tokens: null, finished_at: null},
    ]) {
      expect(unusualRuns([run, ...peers.slice(1), {...peers[0], ...changed}], kind)).toEqual([]);
    }
  }
  expect(
    unusualRuns([{...run, prompt_tokens: 3999}, ...peers.map((r) => ({...r, prompt_tokens: 2}))], "input"),
  ).toEqual([]);
});

it("groups only visible tool results and deduplicates seq within a run", () => {
  const event = (seq: number, status = "failed", service = "mcp"): RunEvent => ({
    id: String(seq),
    created_at: run.started_at,
    seq,
    type: "tool.result",
    run_id: "r",
    payload: {tool: "read", status, mcp_service: service},
  });
  const items = [event(1), event(1), event(2), event(3, "failed", "other"), {...event(4), run_id: "x"}];
  expect(repeatedTools([run], items)).toEqual([]);
  expect(repeatedTools([run], [...items, event(5, "succeeded")])).toMatchObject([
    {failed: 2, tool: "mcp / read"},
  ]);
});

it("uses full UTC days, same currency and a priced per-run median", () => {
  const days = [100, 1, 2, 3, 4, 100].map(
    (n, i) =>
      ({
        key: `2026-02-0${i + 1}`,
        runs_with_cost: 3,
        cost_micros: n * 3000000,
        currency: "USD",
      }) as UsageBucket,
  );
  expect(costSignal(days)).toMatchObject({average: 4, baseline: 2, high: true, days: 3});
  expect(costSignal(days.map((d, i) => (i === 1 ? {...d, currency: "EUR"} : d)))).toBeNull();
  expect(costSignal(days.map((d, i) => (i === 4 ? {...d, runs_with_cost: 2} : d)))).toBeNull();
  expect(costSignal(days.map((d) => ({...d, cost_micros: 0})))).toMatchObject({high: false});
});
