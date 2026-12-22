import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {request} from "../../api";
import type {Run, RunEvent} from "../../types";
import {deliverySummary, RunDelivery} from "./RunDelivery";

vi.mock("../../api", () => ({request: vi.fn()}));
const run = {
  id: "r",
  status: "succeeded",
  started_at: "2026-12-01T12:00:00Z",
  finished_at: "2026-12-01T12:00:07Z",
  tool_calls: 2,
  iterations: 4,
} as Run;
function event(type: string, payload: Record<string, unknown>): RunEvent {
  return {id: "e", seq: 1, run_id: "r", type, payload, created_at: run.started_at};
}
it("distinguishes succeeded runs with incomplete evidence from verified checks", () => {
  expect(deliverySummary(run, [], [])[0]).toContain("证据不足");
  const list = deliverySummary(
    run,
    [
      event("task.delivery", {status: "incomplete", reasons: ["project_check", "criteria_gap"]}),
      event("task.diagnosis", {category: "authorization", tool: "test"}),
      event("task.project_check", {script: "build", exit_code: 1, status: "failed"}),
    ],
    [],
  );
  expect(list[0]).toContain("未完成");
  expect(list.join(" ")).toMatch(/验收标准未全部满足.*授权.*npm run build.*退出码 1/);
});
it("fetches checkpoints only when requested and shows resource data", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  vi.mocked(request)
    .mockResolvedValueOnce({calls: 5, tokens: 234, cost: 250000, currency: "USD"})
    .mockResolvedValueOnce({files: [{path: "app.js", diff: "--- a/app.js\n+++ b/app.js\n@@\n-old\n+new"}]});
  async function click(label: string) {
    await act(async () => {
      const button = Array.from(host.querySelectorAll<HTMLElement>("button,summary")).find((b) =>
        b.textContent?.includes(label),
      );
      expect(button).toBeDefined();
      button?.click();
    });
  }
  try {
    await act(async () => root.render(<RunDelivery run={run} calls={[]} events={[]} truncated={false} />));
    expect(request).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("234 Token");
    expect(host.textContent).toContain("0.250000 USD");
    await click("查看文件修改");
    await click("app.js");
    expect(host.querySelector(".added")?.textContent).toBe("+new");
    expect(host.querySelector(".removed")?.textContent).toBe("-old");
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
