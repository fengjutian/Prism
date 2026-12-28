import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {diagnoseRun, RunDiagnostics} from "./RunDiagnostics";

function event(type: string, payload: RunEvent["payload"] = {}): RunEvent {
  return {type, payload, id: "event", run_id: "r", seq: 1, created_at: ""};
}
const failed = event("tool.result", {tool: "build", status: "failed", arguments: "private"});
const fixed = event("task.fix_verified", {tool: "build"});

it("groups a failure streak without claiming a loop and retains both replay positions", () => {
  const {findings} = diagnoseRun([failed, event("model.request"), failed, failed, failed, fixed]);
  expect(findings).toMatchObject([{kind: "repeated", first: 0, last: 4, count: 4}, {kind: "verified"}]);
});

it("resets on interruption, approval, other tools, replan and successful retest", () => {
  for (const boundary of [
    fixed,
    event("task.replan"),
    event("tool.result", {tool: "other", status: "failed"}),
    event("tool.interrupted", {tool: "build", status: "cancelled"}),
    event("tool.result", {tool: "build", status: "pending_approval"}),
    event("tool.result", {tool: "build", status: "succeeded"}),
  ]) {
    expect(diagnoseRun([failed, failed, boundary, failed]).findings.some((f) => f.kind === "repeated")).toBe(
      false,
    );
  }
});

it("keeps distinct stop reasons and past evidence gaps when the latest delivery passes", () => {
  const result = diagnoseRun([
    event("task.stalled"),
    event("task.supplement_stopped", {reason: "limit"}),
    event("task.supplement_stopped", {reason: "no_progress"}),
    event("task.delivery", {status: "incomplete", reasons: ["missing_test_evidence", "review_gap"]}),
    event("task.delivery", {status: "verified"}),
  ]);
  expect(result.findings.map((f) => f.kind)).toEqual(["stalled", "limit", "noProgress", "test", "review"]);
  expect(result.delivery).toBe(4);
});

it.each([true, false])("jumps to the last failure and does not expose raw inputs (en=%s)", async (en) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  localStorage.setItem("agent-platform.language", en ? "en" : "zh-CN");
  const rootNode = document.createElement("div");
  const root = createRoot(rootNode);
  const jump = vi.fn();
  const events = [failed, failed, failed, fixed, event("task.delivery", {status: "incomplete"})].map(
    (e, i) => ({...e, seq: 10 + i}),
  );
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunDiagnostics events={events} jump={jump} />
        </PreferencesProvider>,
      ),
    );
    await act(async () => {
      rootNode.querySelector("summary")?.click();
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
    expect(rootNode.textContent).toContain(en ? "Incomplete" : "未完成");
    expect(rootNode.textContent).toContain(en ? "Original command" : "原命令");
    expect(rootNode.textContent).not.toContain("private");
    const end = Array.from(rootNode.querySelectorAll("button")).find((b) => b.textContent === "#12");
    await act(async () => end?.click());
    expect(jump).toHaveBeenCalledWith(2);
  } finally {
    await act(async () => root.unmount());
    localStorage.clear();
    vi.unstubAllGlobals();
  }
});
