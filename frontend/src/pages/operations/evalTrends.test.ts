import {expect, it} from "vitest";
import {type Batch, batchChanges, batchTrend} from "./evalTrends";

const first: Batch = {
  id: "1",
  suite_id: "s",
  agent_id: "a",
  status: "failed",
  created_at: "2026-01-01",
  results: [
    {name: "x", failures: ["contains"]},
    {name: "y", failures: []},
  ],
};
const second = {
  ...first,
  id: "2",
  created_at: "2026-01-02",
  results: [
    {name: "x", failures: [], model: "new"},
    {name: "y", failures: ["max_duration_ms"], model: "new"},
  ],
};
it("retains regressions and recoveries even at the same pass rate", () => {
  const [latest, base] = batchTrend([first, second], "s", "a", ["x", "y"]);
  expect(latest.id).toBe("2");
  expect(latest.passed).toBe(base.passed);
  expect(
    batchChanges(latest, base).map((c) => [c.current.name, c.previous.failures, c.current.failures]),
  ).toEqual([
    ["x", ["contains"], []],
    ["y", [], ["max_duration_ms"]],
  ]);
});
it("rejects invalid baselines and unrelated reports", () => {
  const jobs = [
    {...first, status: "cancelled"},
    {...first, status: "running"},
    {...first, agent_id: "b"},
    {...first, suite_id: "t"},
    {...first, results: first.results.slice(1)},
    {...first, results: [first.results[0], {name: "y", failures: ["execution"]}]},
    {...first, results: [first.results[0], first.results[0]]},
  ];
  expect(batchTrend(jobs, "s", "a", ["x", "y"])).toEqual([]);
});
