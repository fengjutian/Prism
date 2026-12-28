import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import type {Run, RunEvent} from "../../../types";
import {api} from "../../../api";
import {BrowserMonitor} from "./BrowserMonitor";
import {RunControls} from "../runs/RunControls";
import {deliverySummary} from "../runs/RunDelivery";
import {PreferencesProvider} from "../../../preferences/Preferences";

it("displays scope and counts model-reviewed criteria", () => {
  const events = [
    {type: "task.coverage", payload: {total: 4, covered: 3}},
    {type: "project.scope", payload: {stack: ["Python"], paths: ["billing.py"]}},
  ].map((e, i): RunEvent => ({...e, id: String(i), seq: i, run_id: "r", created_at: ""}));
  expect(deliverySummary({status: "running"} as Run, events, [])).toEqual(
    expect.arrayContaining(["需求覆盖 · 3/4 · 75%", "技术栈 · Python", "可能受影响 · billing.py"]),
  );
});
it("opens a plan as a side panel and filters live browser profiles by agent", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  const sessions = vi.spyOn(api, "browserSessions").mockResolvedValue([
    {profile: "mine", agent_id: "a"},
    {profile: "unrelated", agent_id: "b"},
  ] as Awaited<ReturnType<typeof api.browserSessions>>);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const click = async (label: string) =>
    act(async () => {
      Array.from(document.querySelectorAll("button"))
        .find((b) => b.textContent === label)
        ?.click();
    });
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunControls
            id="c"
            tools={[
              {
                tool: "write_todos",
                status: "succeeded",
                result: {todos: [{content: "step", status: "in_progress"}]},
                renderer: "",
                errorCode: "",
                errorMessage: "",
                completedAt: 1,
              },
            ]}
          />
          <BrowserMonitor agent="a" />
        </PreferencesProvider>,
      ),
    );
    await click("侧栏计划");
    expect(host.querySelector(".plan-sidebar")?.textContent).toContain("step");
    await click("收起侧栏");
    expect(host.querySelector(".plan-sidebar")).toBeNull();
    expect(sessions).not.toHaveBeenCalled();
    await click("浏览器画面");
    expect(document.body.textContent).toContain("mine");
    expect(document.body.textContent).not.toContain("unrelated");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    sessions.mockRestore();
    vi.unstubAllGlobals();
  }
});
