import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import type {Conversation} from "../../../types";
import {RunCenter} from "./RunCenter";

const events = vi.hoisted(() => vi.fn());
vi.mock("../../../api", () => ({
  request: async () => ({calls: 0}),
  api: {
    runs: async () => ({items: [{id: "r", status: "running", started_at: "2026-12-01T00:00:00Z"}], total: 1}),
    runEvents: events,
    toolInvocations: async () => ({items: [], total: 0}),
  },
}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({language: "zh", t: (text: string) => text}),
}));
vi.mock("../../../stores/chat", () => ({useChat: () => []}));

it("appends live events and stops fetching after leaving a run", async () => {
  vi.useFakeTimers();
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  const root = createRoot(host);
  events
    .mockResolvedValueOnce({items: [{seq: 1, type: "task.supplement", payload: {attempt: 1}}], total: 1})
    .mockResolvedValueOnce({
      items: [{seq: 2, type: "task.supplement_stopped", payload: {reason: "limit"}}],
      total: 2,
    });
  async function click(text: string) {
    await act(async () =>
      Array.from(host.querySelectorAll("button"))
        .find((b) => b.textContent === text)
        ?.click(),
    );
  }
  try {
    await act(async () =>
      root.render(<RunCenter conversation={{id: "c", agent_id: "a"} as Conversation} navigate={vi.fn()} />),
    );
    await click("r");
    expect(host.textContent).toContain("第 1 次自动补跑");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(events).toHaveBeenLastCalledWith("r", {offset: 1, limit: 200});
    expect(host.textContent).toContain("已达到次数上限");
    await click("返回任务列表");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(events).toHaveBeenCalledTimes(2);
  } finally {
    await act(async () => root.unmount());
    vi.useRealTimers();
  }
});
