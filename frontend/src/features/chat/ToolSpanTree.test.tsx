import {expect, it} from "vitest";
import type {RunEvent} from "../../types";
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
