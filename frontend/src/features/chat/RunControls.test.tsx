import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import {RunControls} from "./RunControls";
import {request} from "../../api";

vi.mock("../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api")>()),
  request: vi.fn(),
}));

it("shows the latest plan and keeps unsent instructions after a run closes", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const click = (label: string) =>
    Array.from(host.querySelectorAll("button"))
      .find((b) => b.textContent === label)!
      .click();
  const plan = (content: string) => ({
    tool: "write_todos",
    status: "succeeded",
    result: {todos: [{content, status: "in_progress"}]},
    renderer: "",
    errorCode: "",
    errorMessage: "",
    completedAt: 1,
  });
  try {
    useChat.setState({
      conversation: {id: "c", agent_id: "a", title: "test", mode: "craft", created_at: "", updated_at: ""},
      activeRun: {id: "r", conversationId: "c"},
      busy: true,
      input: "draft",
    });
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunControls id="c" tools={[plan("旧步骤"), plan("检查报表")]} />
        </PreferencesProvider>,
      ),
    );
    expect(host.querySelector(".chat-run-focus")?.textContent).toContain("检查报表");
    expect(host.querySelector(".chat-run-details")).toBeNull();
    await act(async () => click("展开计划"));
    expect(host.querySelector(".chat-run-details")?.textContent).toContain("检查报表");
    expect(host.textContent).not.toContain("旧步骤");
    const renderProgress = async (status: string) => {
      const update = plan("当前任务");
      update.result.todos = [
        {content: "准备", status: "completed"},
        {content: "当前任务", status},
      ];
      await act(async () =>
        root.render(
          <PreferencesProvider>
            <RunControls id="c" tools={[update]} />
          </PreferencesProvider>,
        ),
      );
    };
    await renderProgress("in_progress");
    expect(host.querySelector(".chat-run-plan")?.textContent).toContain("1/2");
    expect(host.querySelector(".chat-run-focus")?.textContent).toContain("当前任务");
    expect(host.querySelectorAll(".chat-run-details .tool-todo")).toHaveLength(2);
    await renderProgress("completed");
    expect(host.querySelector(".chat-run-plan")?.textContent).toContain("100%");
    expect(host.querySelector(".chat-run-focus")?.textContent).toBe("全部步骤已完成");
    await act(async () => click("收起计划"));
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunControls id="c" tools={[plan("下一步")]} />
        </PreferencesProvider>,
      ),
    );
    expect(host.querySelector(".chat-run-focus")?.textContent).toContain("下一步");
    expect(host.querySelector(".chat-run-details")).toBeNull();
    expect(host.textContent).toContain("展开计划");
    await act(async () => click("补充要求"));
    const input = host.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(input, "只查本月");
      input.dispatchEvent(new Event("input", {bubbles: true}));
    });
    vi.mocked(request).mockRejectedValueOnce(new Error("已结束"));
    await act(async () => click("发送补充要求"));
    expect(request).toHaveBeenCalledWith("/conversations/c/runs/r/steer", {
      method: "POST",
      body: JSON.stringify({text: "只查本月"}),
    });
    expect(input.value).toBe("只查本月");
    await act(async () => {
      useChat.setState({activeRun: null, busy: false});
    });
    await act(async () => click("移到输入框"));
    expect(useChat.getState().input).toBe("draft\n只查本月");
  } finally {
    act(() => root.unmount());
    host.remove();
    useChat.getState().reset();
    vi.unstubAllGlobals();
  }
});
