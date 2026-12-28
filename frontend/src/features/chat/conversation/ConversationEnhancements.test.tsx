import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../../api";
import {ContextUsage} from "../history/HistoryAndUsage";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {clarify, planInstruction, sameResults, withLocks} from "./conversationHelpers";
import type {ToolResultEntry, RunEvent} from "../../../types";

it("attaches locked excerpts once and only in their own chat", () => {
  const key = "prism:marks:owner";
  localStorage.setItem(
    key,
    JSON.stringify([
      {kind: "lock", cid: "c", text: "keep"},
      {kind: "bookmark", cid: "c", text: "ignore"},
      {kind: "lock", cid: "d", text: "private"},
    ]),
  );
  try {
    const first = withLocks("owner", "c", "question");
    expect(first).toContain("keep");
    expect(first).not.toMatch(/ignore|private/);
    expect(withLocks("owner", "c", first)).toEqual(first);
    expect(withLocks("other", "c", "question")).toEqual("question");
  } finally {
    localStorage.removeItem(key);
  }
});
it("suggests concrete requirements without repeatedly prompting", () => {
  expect(clarify("优化一下")?.choices).toContain("响应速度与性能");
  expect(clarify("优化一下\n响应速度与性能")).toBeNull();
  expect(clarify("/开发")).toBeNull();
  expect(clarify("开发")?.choices.length).toBe(3);
});
it("resumes at the chosen step and leaves prior steps out", () => {
  const rows = ["build", "test", "ship"].map((content, i) => ({
    content,
    status: i ? "pending" : "completed",
  }));
  expect(planInstruction(rows, 0, false)).not.toContain("build");
  expect(planInstruction(rows, 2, true)).toContain("3. ship");
  expect(planInstruction(rows, 2, true)).not.toMatch(/build|test/);
});
it("alerts only for a streak of equivalent tool results", () => {
  const entry = {tool: "list", result: {files: ["f"]}, status: "succeeded"} as ToolResultEntry;
  expect(sameResults([entry, entry])).toBe(false);
  expect(sameResults([entry, entry, {...entry, result: {files: ["new"]}}])).toBe(false);
  expect(sameResults([entry, entry, {...entry}])).toBe(true);
});
it("reads the latest model budget from the end of a paginated event log", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  const host = document.createElement("div");
  const root = createRoot(host);
  const page = {offset: 0, total: 110, limit: 100, items: []};
  const events = vi
    .spyOn(api, "runEvents")
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce({
      ...page,
      offset: 10,
      items: [
        {
          type: "model.request",
          id: "e",
          run_id: "r",
          created_at: "2026-12-22T00:00:00Z",
          seq: 110,
          payload: {context: {budget_tokens: 1000, used_tokens: 250}},
        } as RunEvent,
      ],
    });
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <ContextUsage runId="r" />
        </PreferencesProvider>,
      ),
    );
    expect(events).toHaveBeenLastCalledWith("r", {limit: 100, offset: 10});
    expect(host.textContent).toContain("25%");
    expect(host.textContent).toContain("750");
  } finally {
    await act(async () => root.unmount());
    events.mockRestore();
    vi.unstubAllGlobals();
  }
});
