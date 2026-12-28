import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {ContextInspector, contextSeries} from "./ContextInspector";

function point(seq: number, context: Record<string, unknown>): RunEvent {
  return {
    seq,
    id: String(seq),
    run_id: "r",
    created_at: "",
    type: "model.request",
    payload: {
      iteration: seq,
      context,
      context_breakdown: {total_chars: 99999},
      repeated_tool_content: {count: 2, chars: 40},
    },
  };
}
it("preserves unknowns and only compares adjacent estimates with matching sources", () => {
  const rows = [
    point(1, {request_tokens: 0, token_source: "a", request_chars: 15}),
    point(2, {request_tokens: 5, token_source: "a", request_chars: 12}),
    point(3, {request_tokens: 4, token_source: "b", request_chars: 12}),
    point(4, {request_tokens: -1}),
    point(5, {request_tokens: 7, token_source: "b"}),
  ];
  expect(contextSeries(rows, "tokens").map((r) => r.delta)).toEqual([null, 5, null, null, null]);
  expect(contextSeries(rows, "chars").map((r) => r.delta)).toEqual([null, -3, 0, null, null]);
  expect(contextSeries(rows, "chars")[3].total).toBeNull();
});
it.each([false, true])(
  "separates request and message budgets and replays the original event (en=%s)",
  async (en) => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    localStorage.setItem("agent-platform.language", en ? "en" : "zh-CN");
    const host = document.createElement("div");
    const root = createRoot(host);
    const jump = vi.fn();
    const events = [
      point(1, {}),
      {...point(2, {}), type: "context.trimmed"},
      point(3, {
        request_chars: 400,
        used_chars: 310,
        budget_chars: 300,
        tool_spec_chars: 90,
        over_budget: true,
        memory_chars: 888,
        system_parts_known: false,
        request_tokens: 125,
      }),
    ];
    try {
      await act(async () =>
        root.render(
          <PreferencesProvider>
            <ContextInspector events={events} jump={jump} />
          </PreferencesProvider>,
        ),
      );
      await act(async () => {
        host.querySelector("summary")?.click();
        await new Promise((resolve) => setTimeout(resolve, 10));
      });
      const click = async (label: string) => {
        const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
        expect(button).toBeDefined();
        await act(async () => button?.click());
      };
      expect(host.textContent).toContain("125");
      await click(en ? "Show characters" : "查看字符");
      expect(host.textContent).toContain("310 / 300");
      expect(host.textContent).toContain("400");
      expect(host.textContent).not.toContain("888");
      expect(host.textContent).toContain(en ? "2 copies" : "2 份");
      await click(en ? "Replay #3" : "回放 #3");
      expect(jump).toHaveBeenCalledWith(2);
    } finally {
      await act(async () => root.unmount());
      localStorage.clear();
      vi.unstubAllGlobals();
    }
  },
);
