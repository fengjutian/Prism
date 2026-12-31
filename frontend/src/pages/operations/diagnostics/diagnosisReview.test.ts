import {expect, it} from "vitest";
import type {Run, RunEvent, UsageBucket} from "../../../types";
import {compareCost, compareQuality, compareRuns, issueId, readIssues} from "./diagnosisReview";

const since = Date.parse("2026-03-01T10:00:00Z");
const target = {model: "m", agent: "a", source: "original", before: 5000};
const runs = [1, 2, 3, 4].map(
  (i) =>
    ({
      id: String(i),
      status: "succeeded",
      agent_id: "a",
      model: "m",
      started_at: `2026-03-01T10:00:0${i}Z`,
      prompt_tokens: i * 100,
    }) as Run,
);

it("uses the latest three valid post-fix runs for the same agent and model", () => {
  const s = {...target, kind: "input" as const};
  expect(compareRuns(s, since, runs, [])).toEqual({after: 300, count: 3, refs: ["4", "3", "2"]});
  expect(compareRuns(s, since + 2000, runs, [])).toBeNull();
  expect(
    compareRuns(
      s,
      since,
      [...runs.slice(0, 2), {...runs[2], model: "other"}, {...runs[3], status: "failed"}],
      [],
    ),
  ).toBeNull();
});

it("uses distinct calls from the same service and tool", () => {
  const s = {...target, kind: "tool" as const, tool: "read", service: "mcp", before: 100};
  const events = runs.map(
    (r) =>
      ({
        run_id: r.id,
        id: r.id,
        created_at: r.started_at,
        seq: 1,
        type: "tool.result",
        payload: {tool: "read", mcp_service: "mcp", status: r.id === "1" ? "failed" : "succeeded"},
      }) as RunEvent,
  );
  expect(compareRuns(s, since, runs, [...events, events[0]])).toMatchObject({after: 25, count: 4});
  expect(compareRuns({...s, service: "other"}, since, runs, events)).toBeNull();
  expect(issueId(s)).not.toBe(issueId({...s, service: "other"}));
});

it("rejects incomplete and interrupted batches and tracks original failed positions", () => {
  const s = {
    kind: "quality" as const,
    source: "b",
    agent: "a",
    suite: "s",
    count: 2,
    indices: [1],
    before: 1,
  };
  const job = {
    id: "c",
    suite_id: "s",
    agent_id: "a",
    status: "failed",
    created_at: "2026-03-02",
    results: [
      {name: "a", failures: ["contains"]},
      {name: "b", failures: []},
    ],
  };
  expect(compareQuality(s, since, [job])).toEqual({after: 0, refs: ["c"], count: 1});
  expect(
    compareQuality(s, since, [
      {...job, results: job.results.slice(1)},
      {...job, status: "cancelled"},
      {...job, created_at: "2026-03-01"},
      {...job, results: [job.results[0], {name: "b", failures: ["execution"]}]},
    ]),
  ).toBeNull();
});

it("excludes the day of the fix, mixed currencies and the current partial day", () => {
  const s = {kind: "cost" as const, source: "2026-02-28", currency: "USD", before: 5};
  const days = [0, 1, 2, 3, 4].map(
    (i) =>
      ({
        key: i ? `2026-03-0${i}` : "2026-02-28",
        runs_with_cost: 4,
        cost_micros: 8000000,
        currency: i === 3 ? "EUR" : "USD",
      }) as UsageBucket,
  );
  expect(compareCost(s, since, days)).toEqual({after: 2, refs: ["2026-03-02"], count: 4});
  expect(compareCost(s, since, days.slice(0, 3))).toBeNull();
});

it("does not overwrite malformed journals", () => {
  expect(readIssues(null)).toEqual([]);
  expect(() => readIssues('[{"signal":{}}]')).toThrow();
});
