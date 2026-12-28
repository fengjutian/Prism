import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {RunControls} from "./RunControls";
import {request} from "../../../api";

vi.mock("../../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../api")>()),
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
    const card = host.querySelector<HTMLElement>(".run-card")!;
    const grip = card.querySelector<HTMLElement>(".run-card-grip")!;
    grip.setPointerCapture = vi.fn();
    await act(async () => {
      grip.dispatchEvent(new MouseEvent("pointerdown", {bubbles: true, clientX: 10, clientY: 15}));
      grip.dispatchEvent(new MouseEvent("pointermove", {bubbles: true, clientX: 110, clientY: 215}));
    });
    expect(card.style.left).toContain("100px");
    expect(card.style.top).toContain("200px");
    const corner = card.querySelector<HTMLElement>(".run-card-resize.left")!;
    corner.setPointerCapture = vi.fn();
    vi.spyOn(card, "getBoundingClientRect").mockReturnValue(new DOMRect(400, 100, 320, 300));
    await act(async () => {
      grip.dispatchEvent(new MouseEvent("lostpointercapture", {bubbles: true}));
      corner.dispatchEvent(new MouseEvent("pointerdown", {bubbles: true, clientX: 400, clientY: 400}));
      corner.dispatchEvent(new MouseEvent("pointermove", {bubbles: true, clientX: 300, clientY: 490}));
    });
    expect(card.style.getPropertyValue("--card-width")).toContain("420px");
    expect(card.style.height).toContain("390px");
    expect(card.style.left).toContain("300px");
    const right = card.querySelector<HTMLElement>(".run-card-resize.right")!;
    right.setPointerCapture = vi.fn();
    vi.mocked(card.getBoundingClientRect).mockReturnValue(new DOMRect(300, 100, 420, 390));
    await act(async () => {
      corner.dispatchEvent(new MouseEvent("lostpointercapture", {bubbles: true}));
      right.dispatchEvent(new MouseEvent("pointerdown", {bubbles: true, clientX: 720, clientY: 490}));
      right.dispatchEvent(new MouseEvent("pointermove", {bubbles: true, clientX: 780, clientY: 490}));
    });
    expect(card.style.getPropertyValue("--card-width")).toContain("480px");
    expect(card.style.left).toContain("300px");
    await act(async () => card.querySelector<HTMLButtonElement>('[aria-label="最小化任务卡片"]')!.click());
    expect(card.querySelector(".chat-run-details")?.closest("[hidden]")).toBeTruthy();
    await act(async () => card.querySelector<HTMLButtonElement>('[aria-label="还原任务卡片"]')!.click());
    expect(card.querySelector(".chat-run-details")?.closest("[hidden]")).toBeNull();
    expect(card.style.height).toContain("390px");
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
            <RunControls id="c" tools={[update, {...update, tool: "workspace.read"}]} />
          </PreferencesProvider>,
        ),
      );
    };
    await renderProgress("in_progress");
    const rows = host.querySelectorAll(".chat-run-details .tool-todo");
    expect(rows[0].querySelector(".run-step-records")).toBeNull();
    expect(rows[1].textContent).toContain("查看记录（1）");
    await act(async () => click("查看记录（1）"));
    expect(rows[1].textContent).toContain("workspace.read");
    await act(async () => click("查看记录（1）"));
    expect(rows[1].textContent).not.toContain("workspace.read");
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
