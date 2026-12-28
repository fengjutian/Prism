import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {request} from "../../../api";
import type {Run, RunEvent, ToolInvocation} from "../../../types";
import {deliverySummary, RunDelivery} from "./RunDelivery";

vi.mock("../../../api", () => ({request: vi.fn()}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));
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
it("reports correction attempts and why corrections stopped", () => {
  const summary = deliverySummary(
    run,
    [
      event("task.supplement", {steps: ["复查遗漏"]}),
      event("task.supplement", {attempt: 2, steps: ["验证页面"]}),
      event("task.supplement_stopped", {reason: "limit", remaining: 3}),
      event("task.delivery", {status: "incomplete", reasons: ["missing_replica_evidence"]}),
    ],
    [],
  ).join(" ");
  expect(summary).toContain("补充步骤 · 复查遗漏");
  expect(summary).toContain("第 2 次自动补跑 · 验证页面");
  expect(summary).toContain("已达到次数上限 · 当时剩余 3 项");
  expect(summary).toContain("网站交付证据不完整");
});

it("updates the visible progress without carrying corrections across goals", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  vi.mocked(request).mockResolvedValueOnce({calls: 1});
  const calls = [
    {
      tool_name: "write_todos",
      status: "succeeded",
      result: {
        todos: [
          {content: "编码", status: "completed"},
          {content: "检查页面", status: "in_progress"},
        ],
      },
    },
  ] as ToolInvocation[];
  const events = [event("task.supplement_stopped", {reason: "no_progress", remaining: 1})];
  const render = () =>
    act(async () => {
      root.render(
        <RunDelivery
          run={{...run, status: "running"}}
          calls={calls}
          events={[...events]}
          truncated={false}
        />,
      );
    });
  try {
    await render();
    expect(host.textContent).toContain("已完成 1/2");
    expect(host.textContent).toContain("正在处理 · 检查页面");
    expect(host.querySelector('[role="status"]')?.textContent).toContain("未完成项没有减少");
    events.push(event("task.goal_changed", {}));
    await render();
    expect(host.querySelector('[role="status"]')).toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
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
