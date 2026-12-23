import {expect, it, vi} from "vitest";
import {resumeRunStream} from "./chatStream";

it("replays capability snapshots and accepts older turn events", async () => {
  const capabilities = {phase: "replan", reason: "denied", calls: 4, offered: 2, probes: 3};
  const events = [{turn: 1}, {turn: 2, capabilities}];
  const body = events
    .map((event) => `event: model.turn_started\ndata: ${JSON.stringify(event)}\n\n`)
    .join("");
  const onModelTurn = vi.fn();
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body)));
  try {
    await resumeRunStream("run_test", {onModelTurn});
    expect(onModelTurn.mock.calls).toEqual([
      [1, undefined],
      [2, capabilities],
    ]);
  } finally {
    vi.unstubAllGlobals();
  }
});

it("preserves absolute retry deadlines on replay", async () => {
  const body = 'event: model.retry_wait\ndata: {"kind":"rate_limit","until_ms":1234}\n\n';
  const onRetryWait = vi.fn();
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body)));
  try {
    await resumeRunStream("run_test", {onRetryWait});
    expect(onRetryWait).toHaveBeenCalledWith({kind: "rate_limit", until: 1234});
  } finally {
    vi.unstubAllGlobals();
  }
});
