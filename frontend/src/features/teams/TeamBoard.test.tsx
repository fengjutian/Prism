import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import type {Team} from "../../types";
import {TeamBoard} from "./TeamBoard";

const mocks = vi.hoisted(() => ({request: vi.fn()}));
vi.mock("../../client/transport", () => ({request: mocks.request}));
vi.mock("../../preferences/Preferences", () => ({usePreferences: () => ({t: (s: string) => s})}));

it("shows member deliveries and shared files and records acceptance for the current run", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  let accepted = false;
  mocks.request.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/preferences")) {
      if (init?.method === "PUT") return JSON.parse(String(init.body));
      return {workspace: "managed", memory: "", offline: true};
    }
    if (url.endsWith("/readiness")) return {access: {}};
    if (url.endsWith("/review")) {
      expect(JSON.parse(String(init?.body))).toEqual({run_id: "run1", accept: true, note: ""});
      accepted = true;
      return {};
    }
    if (url.endsWith("/files")) return {backend: "local", files: ["notes.md"]};
    if (url.includes("/files?path=")) return {path: "notes.md", text: "文件预览"};
    if (url.includes("/sessions/s1?"))
      return {
        id: "run1",
        status: "succeeded",
        answer: "交付结果",
        files: [],
        review: accepted ? {accept: true, note: ""} : null,
        members: [{id: "c1", name: "成员甲", task: "写报告", answer: "报告已完成", status: "succeeded"}],
      };
    if (init?.method === "POST") return {id: "s1"};
    return [];
  });
  const click = async (label: string) =>
    act(async () => {
      const button = Array.from(document.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === label,
      );
      expect(button, label).toBeTruthy();
      button?.click();
    });
  try {
    const team = {id: "t", name: "测试", supervisor_name: "主持人", members: []} as unknown as Team;
    const error = vi.fn();
    await act(async () => root.render(<TeamBoard team={team} close={() => {}} onError={error} />));
    await click("工作区设置与团队记忆");
    const memory = document.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(memory, "团队笔记");
      memory.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await click("保存记忆和默认工作区");
    expect(mocks.request).toHaveBeenCalledWith("/teams/t/preferences", {
      method: "PUT",
      body: JSON.stringify({workspace: "managed", memory: "团队笔记"}),
    });
    expect(document.body.textContent).toContain("已启用团队记忆");
    const input = document.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(input, "协作任务");
      input.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await click("发起协作");
    expect(mocks.request).toHaveBeenCalledWith("/teams/t/sessions/s1/dispatch", {
      method: "POST",
      body: JSON.stringify({message: "协作任务"}),
    });
    expect(document.body.textContent).toContain("报告已完成");
    await click("查看共享工作区");
    await click("notes.md");
    expect(document.body.textContent).toContain("文件预览");
    await click("通过验收");
    expect(document.body.textContent).toContain("已验收");
    expect(error).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
