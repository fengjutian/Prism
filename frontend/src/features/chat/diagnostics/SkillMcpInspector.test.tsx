import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {inspectSkillsAndMcp, SkillMcpInspector, summarizeCalls} from "./SkillMcpInspector";

function event(seq: number, payload: RunEvent["payload"], type = "tool.result"): RunEvent {
  return {seq, id: String(seq), type, payload, run_id: "r", created_at: ""};
}
const call = {tool: "echo", mcp_service: "local", status: "succeeded"};
const events = [
  event(
    1,
    {skills: ["report", "design"], context: {system_parts_known: true, skills_chars: 405}},
    "run.started",
  ),
  event(2, {...call, duration_ms: 0}),
  event(3, {...call, status: "failed", duration_ms: 100, error_code: "TIMEOUT", error_message: "private"}),
  event(4, {...call, status: "pending_approval"}),
  event(5, {...call, status: "denied"}),
  event(6, {...call, duration_ms: -1}),
  event(7, {tool: "mcp.unknown", status: "succeeded"}),
  event(8, {tool: "exec", status: "succeeded", mounted_skills: ["report", "report"]}),
];
it("uses explicit attribution and separates missing timings from zero", () => {
  const data = inspectSkillsAndMcp(events);
  expect(data.loaded.size).toBe(2);
  expect([...data.mounts]).toEqual([["report", [7]]]);
  expect(data.services.size).toBe(1);
  expect(summarizeCalls(data.services.get("local") ?? [])).toEqual({
    total: 3,
    failed: 1,
    rate: 66.7,
    count: 2,
    mean: 50,
    p95: 100,
  });
  expect(summarizeCalls([]).mean).toBeNull();
});
it.each([false, true])("renders localized aggregate evidence and replays the failure (en=%s)", async (en) => {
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
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <SkillMcpInspector events={events} jump={jump} />
        </PreferencesProvider>,
      ),
    );
    await act(async () => {
      host.querySelector("summary")?.click();
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
    expect(host.textContent).toContain(en ? "template mounts" : "模板挂载");
    expect(host.textContent).toContain("66.7%");
    expect(host.textContent).toContain("TIMEOUT");
    expect(host.textContent).not.toContain("private");
    await act(async () =>
      Array.from(host.querySelectorAll("button"))
        .find((b) => b.textContent?.includes("#3"))
        ?.click(),
    );
    expect(jump).toHaveBeenCalledWith(2);
  } finally {
    await act(async () => root.unmount());
    localStorage.clear();
    vi.unstubAllGlobals();
  }
});
