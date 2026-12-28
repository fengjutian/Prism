import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../../api";
import {useChat} from "../../../stores/chat";
import {ChatCanvas} from "../canvas/ChatCanvas";
import {nextSteps} from "./SmartTask";
import {GoalDesk} from "./GoalDesk";
import type {Conversation, WorkflowExecutionDetail} from "../../../types";
import {previewDocument, replaceFragment} from "../canvas/CanvasEdit";
import {
  assignProject,
  canvasKey,
  cleanLocal,
  goalSpec,
  instructions,
  skillDraft,
} from "../workspace/projectState";

vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));

it("prioritizes blockers and cites evidence when the answer includes sources", () => {
  expect(nextSteps("执行失败，代码异常")[0][0]).toBe("排查阻塞");
  expect(nextSteps("报告 https://example.org")[0][0]).toBe("复核证据");
});

it("restores a background research job and quotes the result only on request", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const conversation = {id: "c", agent_id: "a", mode: "ask"} as Conversation;
  const row = {
    id: "run1",
    status: "succeeded",
    node_outputs: {s5: {text: "目标判定：部分达标", web_reads: 0}},
  } as unknown as WorkflowExecutionDetail;
  const run = vi.spyOn(api, "runWorkflow").mockResolvedValue(row);
  vi.spyOn(api, "createWorkflowDefinition").mockResolvedValue({id: "wf"} as Awaited<
    ReturnType<typeof api.createWorkflowDefinition>
  >);
  vi.spyOn(api, "workflowExecution").mockResolvedValue(row);
  const render = (key: string) =>
    act(async () => {
      root.render(<GoalDesk key={key} owner="owner" conversation={conversation} navigate={vi.fn()} />);
    });
  const click = (label: string) =>
    act(async () => {
      const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
      expect(button).toBeTruthy();
      button?.click();
    });
  try {
    useChat.setState({conversation, input: "研究气候数据"});
    await render("a");
    await click("创建工作流并后台运行");
    expect(run).toHaveBeenCalledTimes(1);
    await render("b");
    expect(run).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("目标复核 · 部分达标");
    expect(host.textContent).toContain("未记录网页正文读取");
    expect(useChat.getState().input).toBe("研究气候数据");
    await click("引用最终报告");
    expect(useChat.getState().input).toContain("目标判定：部分达标");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    localStorage.clear();
    vi.restoreAllMocks();
    useChat.getState().reset();
  }
});

it("isolates project instructions by account, agent and conversation", () => {
  localStorage.clear();
  assignProject("u", "a", "1", "p", "用中文");
  assignProject("u", "a", "2", "p", "用英文");
  expect(instructions("u", "a", "1")).toContain("用英文");
  expect(instructions("u", "b", "1")).toBe("");
  expect(instructions("v", "a", "1")).toBe("");
  cleanLocal("u", "1");
  expect(instructions("u", "a", "1")).toBe("");
  expect(instructions("u", "a", "2")).toContain("用英文");
});
it("separates user input from templates and limits writes to explicitly enabled goal steps", () => {
  const goal = "{{input.secret}}";
  for (const mode of ["研究", "核查"] as const) {
    const {spec, input} = goalSpec(mode, "agent", goal, "", "rules", true);
    expect(spec.nodes.every((n) => n.read_only && n.audit_sources)).toBe(true);
    expect(JSON.stringify(spec)).not.toContain(goal);
    expect(input.goal).toBe(goal);
  }
  const {spec, names} = goalSpec("目标", "a", "交付", "生成\n测试", "", true);
  expect(spec.nodes.map((n) => n.read_only)).toEqual([false, false, true]);
  expect(spec.nodes[2].prompt).toContain("{{s1.text}}");
  expect(spec.edges).toEqual([
    {from: "s1", to: "s2"},
    {from: "s2", to: "s3"},
  ]);
  expect(skillDraft({id: "abc", mode: "目标", names, goal})).toContain("2. 测试");
  expect(() => goalSpec("目标", "a", "g", "", "", false)).toThrow();
});
it("limits edits to the selected range and refuses stale replacements", () => {
  const part = {source: "前中后", start: 1, end: 2};
  expect(replaceFragment("前中后", part, "new")).toBe("前new后");
  expect(replaceFragment("变动了", part, "new")).toBeNull();
});
it("strips active content, redirects and resource loads from preview", () => {
  const html = previewDocument(
    '<meta http-equiv="refresh" content="0;url=https://example.org"><img src="x"><div onclick="alert()">safe</div><script>bad()</script><iframe></iframe><form></form>',
  );
  expect(html).toContain("<div>safe</div>");
  expect(html).toContain("default-src 'none'");
  expect(html).not.toMatch(/<script|onclick|<img|refresh|<iframe|<form/);
});
it("persists edits, sends only the selection, and waits for acceptance", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const key = canvasKey("me", "c");
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const create = vi
    .spyOn(api, "createConversation")
    .mockResolvedValue({id: "isolated"} as Awaited<ReturnType<typeof api.createConversation>>);
  const send = vi
    .spyOn(api, "sendMessage")
    .mockResolvedValue({assistant_message: {content: "new"}} as Awaited<ReturnType<typeof api.sendMessage>>);
  const render = (k: string) =>
    act(async () => {
      root.render(<ChatCanvas key={k} storageKey={key} agent="a" messages={[]} close={() => {}} />);
    });
  function change(el: HTMLTextAreaElement | HTMLInputElement, text: string) {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value")?.set?.call(el, text);
    el.dispatchEvent(new Event("input", {bubbles: true}));
  }
  const click = (text: string) =>
    act(async () => {
      const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === text);
      expect(button).toBeTruthy();
      button?.click();
    });
  try {
    useChat.setState({streamText: "draft"});
    await render("one");
    await act(async () => change(host.querySelector("textarea") as HTMLTextAreaElement, "prefix OLD suffix"));
    expect(localStorage.getItem(key)).toBe("prefix OLD suffix");
    await render("two");
    const area = host.querySelector("textarea") as HTMLTextAreaElement;
    expect(area.value).toBe("prefix OLD suffix");
    await act(async () => {
      area.focus();
      area.setSelectionRange(7, 10);
      area.dispatchEvent(new MouseEvent("mouseup", {bubbles: true}));
    });
    await act(async () => change(host.querySelector("input") as HTMLInputElement, "polish"));
    await click("AI 改写选区");
    expect(create).toHaveBeenCalledWith("a", "ask");
    expect(send.mock.calls[0][1]).toContain("OLD");
    expect(send.mock.calls[0][1]).not.toContain("prefix");
    expect(area.value).toBe("prefix OLD suffix");
    await click("接受修改");
    expect(area.value).toBe("prefix new suffix");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    localStorage.removeItem(key);
    vi.restoreAllMocks();
    useChat.getState().reset();
  }
});
