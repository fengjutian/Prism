import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {RunObservability} from "./RunObservability";

it.each([false, true])("keeps original replay positions across filters and pages (en=%s)", async (en) => {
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
  const events: RunEvent[] = Array.from({length: 27}, (_, i) => ({
    id: String(i),
    run_id: "r",
    seq: i + 10,
    created_at: "",
    type: i === 25 ? "task.validation" : "tool.result",
    payload:
      i === 25
        ? {passed: false, iteration: 1}
        : {
            tool: "build",
            status: i === 26 ? "failed" : "pending_approval",
            arguments: "private",
            iteration: i === 26 ? undefined : 2,
          },
  }));
  async function click(label: string) {
    const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
    expect(button, label).toBeDefined();
    await act(async () => button?.click());
  }
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunObservability events={events} truncated jump={jump} />
        </PreferencesProvider>,
      ),
    );
    await act(async () => {
      host.querySelector("summary")?.click();
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
    expect(host.textContent).toContain(en ? "Loaded records only" : "仅统计已加载的记录");
    expect(host.textContent).not.toContain("private");
    expect(host.textContent).not.toContain("#36");
    await click(en ? "Next page" : "下一页");
    expect(host.textContent).toContain("#36");
    await click(en ? "Checks & fixes · 1" : "验收与修正 · 1");
    expect(host.textContent).not.toContain("#36");
    await click(en ? "Issues · 2" : "异常 · 2");
    await click(en ? "Group by iteration" : "按轮次分组");
    expect(host.textContent).toContain(en ? "Unassigned" : "未标注轮次");
    await click("#36");
    expect(jump).toHaveBeenCalledWith(26);
  } finally {
    await act(async () => root.unmount());
    localStorage.clear();
    vi.unstubAllGlobals();
  }
});
