import {expect, it, vi} from "vitest";
import type {Run, RunEvent} from "../../../types";
import {diffRows, loadRunSummary, summarizeRun} from "./RunDiff";

const mocks = vi.hoisted(() => ({request: vi.fn(), runEvents: vi.fn()}));
vi.mock("../../../api", async (original) => {
  const actual = await original<typeof import("../../../api")>();
  return {...actual, request: mocks.request, api: {...actual.api, runEvents: mocks.runEvents}};
});
const run = {
  id: "a",
  status: "succeeded",
  prompt_tokens: 0,
  completion_tokens: 5,
  started_at: "2026-01-01T00:00:00Z",
  finished_at: "2026-01-01T00:00:02Z",
} as Run;
function event(seq: number, type: string, payload: RunEvent["payload"]): RunEvent {
  return {run_id: "a", seq, type, payload, id: String(seq), created_at: ""};
}

it("compares final delivery separately from run status and reverses signed differences", () => {
  const a = summarizeRun(
    run,
    [
      event(1, "task.delivery", {status: "incomplete"}),
      event(2, "tool.result", {tool: "echo", status: "failed", error_code: "timeout", arguments: "private"}),
      event(3, "task.delivery", {status: "verified", repairs: 1}),
    ],
    false,
  );
  const b = summarizeRun({...run, completion_tokens: 8, finished_at: "invalid"}, [], false);
  const rows = diffRows(a, b, false);
  expect(rows.find((r) => r.label === "总 Token")).toMatchObject({a: 5, b: 8, delta: "+3"});
  expect(rows.find((r) => r.label === "echo · 失败数")).toMatchObject({a: 1, b: 0, delta: "-1"});
  expect(rows.find((r) => r.label === "交付状态")?.a).toBe("verified");
  expect(rows.find((r) => r.label === "耗时 (ms)")).toMatchObject({a: 2000, b: null, delta: "—"});
  expect(JSON.stringify(rows)).not.toContain("private");
  expect(diffRows(b, a, true).find((r) => r.label === "Total tokens")?.delta).toBe("-3");
});

it("loads the final page for long runs and suppresses partial counts and missing usage", async () => {
  mocks.request.mockResolvedValue({...run, prompt_tokens: null});
  mocks.runEvents.mockImplementation(async (_id, {offset, limit}) => ({
    total: 3000,
    items: Array.from({length: limit}, (_, i) =>
      offset + i === 2999
        ? event(3000, "task.delivery", {status: "verified"})
        : event(offset + i + 1, "tool.result", {tool: "echo", status: "succeeded"}),
    ),
  }));
  const a = await loadRunSummary("a", () => true);
  expect(mocks.runEvents).toHaveBeenCalledTimes(10);
  expect(a.delivery?.status).toBe("verified");
  expect(a.tokens).toBeNull();
  expect(
    diffRows(a, summarizeRun(run, [], false), true).find((r) => r.label === "echo · Results"),
  ).toMatchObject({a: null, delta: "—"});
});

it("stops stale loads and rejects mismatched event ownership", async () => {
  mocks.request.mockResolvedValue(run);
  mocks.runEvents.mockReset();
  await expect(loadRunSummary("a", () => false)).rejects.toThrow();
  expect(mocks.runEvents).not.toHaveBeenCalled();
  mocks.runEvents.mockResolvedValue({total: 1, items: [{...event(1, "tool.result", {}), run_id: "b"}]});
  await expect(loadRunSummary("a", () => true)).rejects.toThrow();
});
