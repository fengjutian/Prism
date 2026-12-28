import {expect, it} from "vitest";
import type {RunEvent} from "../../../types";
import {collectToolSpans} from "./ToolSpanTree";

function endpoint(seq: number, span: string, type = "tool.started", parent = "r"): RunEvent {
  return {
    id: String(seq),
    seq,
    type,
    run_id: "r",
    created_at: "",
    payload: {tool: "echo", trace_id: "r", parent_span_id: parent, span_id: span, duration_ms: seq},
  };
}

it("matches interleaved calls by span and keeps replay indexes", () => {
  const {spans} = collectToolSpans([
    endpoint(1, "a"),
    endpoint(2, "b"),
    endpoint(3, "b", "tool.interrupted"),
    endpoint(4, "a", "tool.result"),
  ]);
  expect(spans.map((s) => s.points.map((p) => p.index))).toEqual([
    [0, 3],
    [1, 2],
  ]);
  expect(spans.map((s) => s.duration)).toEqual([4, 3]);
});

it("keeps duplicates, missing ends and invalid parents out of duration calculations", () => {
  const {unlinked, spans} = collectToolSpans([
    endpoint(1, "a"),
    endpoint(2, "a", "tool.result"),
    endpoint(3, "a", "tool.result"),
    endpoint(4, "b"),
    endpoint(5, "c", "tool.result"),
    endpoint(6, "d", "tool.started", "missing"),
    endpoint(7, "r"),
    endpoint(8, ""),
  ]);
  expect(unlinked).toBe(3);
  expect(spans.map((s) => s.duration)).toEqual([null, null, null]);
});

it("pairs model events separately and rejects mixed endpoints", () => {
  const {spans} = collectToolSpans([
    endpoint(1, "m", "model.request"),
    endpoint(2, "m", "model.response"),
    endpoint(3, "mixed", "tool.started"),
    endpoint(4, "mixed", "model.response"),
    endpoint(5, "open", "model.request"),
  ]);
  expect(spans.map((s) => s.duration)).toEqual([2, null, null]);
  expect(spans[0].model).toBe(true);
});

it("retains only valid delegation roles and excludes self links", () => {
  const events = [endpoint(1, "s"), endpoint(2, "s", "tool.result")];
  for (const event of events) event.payload.tool = "spawn_subagents";
  events[1].payload.child_runs = ["initial", "retry", "review", "unknown", "r"].map((role) => ({
    role: role === "r" ? "initial" : role,
    run_id: role,
    index: 1,
  }));
  expect(collectToolSpans(events).spans[0].children.map((c) => c.role)).toEqual([
    "initial",
    "retry",
    "review",
  ]);
});
