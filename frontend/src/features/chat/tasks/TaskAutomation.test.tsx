import {Button} from "@prism/ui";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import type {Run, RunEvent} from "../../../types";
import {phaseName, scriptsOf} from "./TaskAutomation";
import {ChatToolbar} from "../tools/ChatToolbar";
import {deliverySummary} from "../runs/RunDelivery";

vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));

it("shows the layout label on hover over its toolbar icon", async () => {
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <ChatToolbar>
          <Button>专注</Button>
        </ChatToolbar>,
      ),
    );
    const trigger = host.querySelector<HTMLElement>('.toolbar-icon[aria-label="布局"]');
    expect(trigger?.querySelector("button svg")).toBeTruthy();
    await act(async () => {
      trigger?.querySelector("button")?.dispatchEvent(new MouseEvent("mouseover", {bubbles: true}));
      await new Promise((resolve) => setTimeout(resolve, 250));
    });
    expect(document.querySelector(".ui-tooltip")?.textContent).toBe("布局");
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});

it("omits placeholder and unsupported scripts", () => {
  expect(
    scriptsOf(JSON.stringify({scripts: {test: "echo no test specified", check: "tsc", deploy: "deploy"}})),
  ).toEqual(["check"]);
  expect(phaseName(null)).toBe("等待响应");
});
it("shows criteria, context recovery and review gaps", () => {
  const events = [
    {type: "task.acceptance", payload: {criteria: ["lint"]}},
    {type: "task.independent_review", payload: {missing: ["tests"], continued: true}},
    {type: "context.continued", payload: {saved_chars: 100}},
  ].map(
    (event, seq): RunEvent => ({
      ...event,
      seq,
      id: String(seq),
      run_id: "run",
      created_at: "2026-12-22T00:00:00Z",
    }),
  );
  expect(deliverySummary({status: "running"} as Run, events, [])).toEqual(
    expect.arrayContaining([
      "验收标准 · lint",
      "缺漏 · tests",
      "独立复核 · 继续补做",
      "上下文接续 · 最近精简 100 字符",
    ]),
  );
});
it("expands and collapses overflow without losing tools", async () => {
  const el = document.createElement("div");
  const root = createRoot(el);
  await act(async () =>
    root.render(
      <ChatToolbar owner="demo">
        {"abcdefghijklm".split("").map((i) => (
          <span key={i}>tool{i}</span>
        ))}
      </ChatToolbar>,
    ),
  );
  const more = el.querySelector("button[aria-expanded]") as HTMLButtonElement;
  await act(async () => more.click());
  expect(more.textContent).toContain("收起");
  await act(async () => more.click());
  expect(more.textContent).toContain("更多");
  expect(el.textContent).toContain("toolm");
  await act(async () => root.unmount());
});
