import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import type {Run} from "../../../types";
import {ConversationHistory} from "./ConversationHistory";

const runs = vi.hoisted(() => vi.fn());
vi.mock("../../../api", () => ({
  request: async () => ({calls: 0}),
  api: {
    runs,
    runEvents: async () => ({items: [], total: 0}),
    toolInvocations: async () => ({
      items: [{id: "call", tool_name: "word.info", status: "succeeded", result: {pages: 42}}],
      total: 1,
    }),
  },
}));
vi.mock("../../../stores/chat", () => ({useChat: () => []}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({language: "zh", t: (s: string, v: string) => s.replace("{0}", v)}),
}));

it("shows the latest stop reason without loading the history or reporting a false zero", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  const root = createRoot(host);
  const latest = {
    status: "cancelled",
    error_message: "cancel reason",
    tool_calls: 0,
    started_at: "2026-12-31T07:37:28Z",
    finished_at: "2026-12-31T07:39:07Z",
  } as Run;
  runs.mockClear();
  try {
    await act(async () => {
      root.render(<ConversationHistory conversationId="c" latest={latest} />);
    });
    expect(host.textContent).toContain("cancel reason");
    expect(host.textContent).toContain("99.000");
    expect(host.textContent).not.toContain("次工具调用");
    await act(async () => {
      root.render(<ConversationHistory conversationId="d" />);
    });
    expect(host.textContent).not.toContain("cancel reason");
    expect(runs).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});

it("reloads durable history, pages through runs and ignores late responses from another conversation", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  const root = createRoot(host);
  const render = async (id: string) =>
    act(async () => {
      root.render(<ConversationHistory key={id} conversationId={id} />);
    });
  const click = async (text: string) =>
    act(async () => {
      const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.includes(text));
      expect(button).toBeDefined();
      button?.click();
    });
  const run = {
    id: "r",
    started_at: "2026-12-31T07:37:28Z",
    finished_at: "2026-12-31T07:39:07Z",
    status: "cancelled",
    error_message: "cancel reason",
    error_code: "run_cancelled",
  };
  let resolve!: (value: unknown) => void;
  runs
    .mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    )
    .mockResolvedValueOnce({
      items: [run, {...run, id: "f", status: "failed", error_message: "failure reason"}],
      total: 11,
    })
    .mockResolvedValueOnce({items: [{...run, id: "s", status: "succeeded"}], total: 11})
    .mockResolvedValueOnce({items: [run], total: 1});
  try {
    await render("old");
    expect(runs).not.toHaveBeenCalled();
    await click("执行记录");
    await render("new");
    await click("执行记录");
    await act(async () => resolve({items: [], total: 0}));
    expect(host.textContent).toContain("cancel reason");
    expect(host.textContent).toContain("99.000");
    expect(host.textContent).toContain("word.info");
    expect(host.textContent).toContain("42");
    await click("已取消");
    expect(host.textContent).not.toContain("cancel reason");
    await click("任务执行失败");
    expect(host.textContent).toContain("failure reason");
    await click("下一页");
    expect(runs).toHaveBeenLastCalledWith({conversation_id: "new", limit: 10, offset: 10});
    expect(host.textContent).toContain("已完成");
    await click("执行记录");
    expect(host.textContent).not.toContain("word.info");
    await click("执行记录");
    expect(host.textContent).toContain("run_cancelled");
  } finally {
    await act(async () => root.unmount());
  }
});
