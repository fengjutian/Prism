import {act, type ComponentProps} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {it, expect, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import {api, ApiError} from "../../api";
import {useUi} from "../../stores/ui";
import {ChatPanel} from "./ChatPanel";

vi.mock("./composer/ChatComposer", () => ({
  ChatComposer: ({runBar}: {runBar?: import("react").ReactNode}) => (
    <div data-testid="composer">{runBar}</div>
  ),
}));
vi.mock("./messages/ChatMessages", () => ({ChatMessages: () => <div data-testid="messages" />}));
vi.mock("./runs/RunCenter", () => ({PauseControl: () => <span>暂停任务</span>, PromptPreflight: () => null}));
vi.mock("./tools/ChatTools", () => ({ChatTools: () => null, RunWatch: () => null}));
vi.mock("./conversation/ConversationActivity", () => ({ConversationActivity: () => null}));
vi.mock("../approvals/ConversationApprovals", () => ({ConversationApprovals: () => null}));
vi.mock("./tools/ToolPreflight", () => ({ToolPreflight: () => null}));
vi.mock("./slash/slashCommands", async (original) => ({
  ...(await original<typeof import("./slash/slashCommands")>()),
  loadSlashCatalog: vi.fn(),
}));

it("keeps exactly one toolbar and composer across draft, running and idle transitions", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  vi.spyOn(api, "runs").mockResolvedValue({items: [], total: 0, limit: 1, offset: 0});
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const longTitle = "复刻下面的网站，并在当前工作区交付一个可运行的新网站，保留桌面和移动端页面";
  const base = {
    activeAgent: {id: "a", name: "A", model: "agent-default", tool_names: [], skill_names: []},
    conversation: {id: "c", agent_id: "a", title: longTitle, mode: "craft"},
    conversations: [
      {id: "c", agent_id: "a", title: longTitle, mode: "craft"},
      {id: "branch", agent_id: "a", title: longTitle + " (分支) (分支)", mode: "craft"},
    ],
    addConversation: vi.fn(),
    forkCurrent: vi.fn(),
    messages: [],
    mode: "craft",
    pendingText: "",
    streamText: "",
    streamReasoning: "",
    streamLogs: [],
    streamTools: [],
    draftKnowledgeBaseIds: [],
    preparing: false,
  } as unknown as ComponentProps<typeof ChatPanel>;
  const render = async (busy: boolean, turn: number) => {
    await act(async () => {
      useChat.setState({
        busy,
        conversation: base.conversation,
        activeRun: busy ? {id: "r", conversationId: "c"} : null,
        runProgress: busy ? {turn} : null,
      });
      root.render(
        <MemoryRouter>
          <PreferencesProvider>
            <ChatPanel {...base} busy={busy} input={busy ? "" : "开发代码"} />
          </PreferencesProvider>
        </MemoryRouter>,
      );
    });
    expect(host.querySelectorAll('[data-testid="composer"]')).toHaveLength(1);
    expect(host.querySelectorAll('[data-testid="messages"]')).toHaveLength(1);
    expect(host.textContent?.match(/智能路由/g) ?? []).toHaveLength(busy ? 0 : 1);
    expect(host.textContent?.match(/补充要求/g) ?? []).toHaveLength(busy ? 1 : 0);
    expect(host.querySelectorAll(".chat-run-controls")).toHaveLength(busy ? 1 : 0);
    expect(host.querySelectorAll('[data-testid="composer"] .chat-run-controls')).toHaveLength(busy ? 1 : 0);
    if (busy) expect(host.textContent).toContain("执行轮次 " + turn);
  };
  try {
    for (const model of ["local:minimax:DeepSeek-Flash", "local:minimax:DeepSeek-Pro", ""]) {
      base.conversation = {...base.conversation!, model};
      await render(false, 0);
      const label = host.querySelector(".chat-title small");
      expect(label?.textContent).toBe((model.split(":").pop() || "agent-default") + " · A");
      expect(label?.getAttribute("title")).toBe(`A · ${model || "agent-default"}`);
    }
    for (let i = 0; i < 4; i++) {
      await render(false, 0);
      await render(true, 1);
      await render(true, 2);
    }
    await render(false, 0);
    const create = '[aria-label="新建会话"]';
    const quick = host.querySelector<HTMLButtonElement>(".chat-quick-trigger")!;
    await act(async () => quick.click());
    const shortcuts = Array.from(document.querySelectorAll<HTMLButtonElement>(".chat-quick-grid button"));
    expect(shortcuts).toHaveLength(9);
    expect(shortcuts.find((button) => button.textContent === "新建会话")?.disabled).toBe(false);
    expect(shortcuts.find((button) => button.textContent === "提炼记忆")?.disabled).toBe(true);
    expect(shortcuts.find((button) => button.textContent === "执行详情")?.disabled).toBe(true);
    await act(async () => shortcuts.find((button) => button.textContent === "阅读")!.click());
    expect(quick.getAttribute("aria-expanded")).toBe("false");
    expect(host.querySelector(".chat-workspace")?.classList.contains("chat-reading")).toBe(true);
    await act(async () => quick.click());
    const reading = document.querySelector<HTMLButtonElement>('.chat-quick-grid [aria-pressed="true"]')!;
    expect(reading.textContent).toBe("阅读");
    await act(async () => reading.click());
    await act(async () => quick.click());
    const fork = Array.from(document.querySelectorAll<HTMLButtonElement>(".chat-quick-grid button")).find(
      (button) => button.textContent === "分叉会话",
    )!;
    await act(async () => fork.click());
    expect(base.forkCurrent).toHaveBeenCalledTimes(1);
    expect(quick.getAttribute("aria-expanded")).toBe("false");
    const canvas = Array.from(host.querySelectorAll<HTMLButtonElement>(".chat-actions button")).find(
      (button) => button.textContent === "画布",
    )!;
    await act(async () => canvas.click());
    const drawer = document.querySelector<HTMLElement>(".chat-canvas-drawer.ui-drawer-right")!;
    expect(drawer.querySelector(".ui-drawer-title")?.textContent).toBe("对话画布");
    expect(host.querySelector(".chat-workspace .canvas-slot")).toBeNull();
    expect(host.querySelector(".with-canvas")).toBeNull();
    const editor = drawer.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(editor, "画布草稿");
      editor.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await act(async () => drawer.querySelector<HTMLButtonElement>(".ui-drawer-close")!.click());
    expect(canvas.getAttribute("aria-pressed")).toBe("false");
    await act(async () => quick.click());
    const shortcut = Array.from(document.querySelectorAll<HTMLButtonElement>(".chat-quick-grid button")).find(
      (button) => button.textContent === "画布",
    )!;
    await act(async () => shortcut.click());
    expect(canvas.getAttribute("aria-pressed")).toBe("true");
    expect(document.querySelector<HTMLTextAreaElement>(".chat-canvas-drawer textarea")?.value).toBe(
      "画布草稿",
    );
    await act(async () =>
      document.querySelector<HTMLButtonElement>(".chat-canvas-drawer .ui-drawer-close")!.click(),
    );
    expect(host.querySelectorAll(create)).toHaveLength(1);
    expect(host.querySelector(".chat-head " + create)).toBeTruthy();
    await act(async () => host.querySelector<HTMLButtonElement>(".sessions-expand")!.click());
    const session = host.querySelector<HTMLElement>(".session-open")!;
    expect(host.querySelectorAll(".session-open")[1].textContent).toBe("【分支2】" + longTitle);
    await act(async () => {
      session.dispatchEvent(new MouseEvent("mouseover", {bubbles: true}));
      await new Promise((resolve) => setTimeout(resolve, 320));
    });
    expect(document.querySelector(".ui-tooltip")?.textContent).toBe(longTitle);
    await act(async () => {
      session.dispatchEvent(new MouseEvent("mouseout", {bubbles: true}));
    });
    expect(host.querySelectorAll(create)).toHaveLength(1);
    await act(async () => host.querySelector<HTMLButtonElement>(".sessions-head " + create)!.click());
    expect(base.addConversation).toHaveBeenCalledTimes(1);
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="收起会话列表"]')!.click());
    expect(host.querySelector(".chat-head " + create)).toBeTruthy();
    base.messages = ["user", "assistant"].map((role) => ({
      id: role,
      role,
      conversation_id: "c",
      content: "深色主题",
      created_at: "2026-12-01",
    }));
    await render(false, 0);
    const extract = vi
      .spyOn(api, "distillMemories")
      .mockRejectedValueOnce(new ApiError("模型限流（429）", 429))
      .mockResolvedValueOnce([]);
    const trigger = host.querySelector<HTMLButtonElement>('[title="把这段会话提炼成长期记忆"]')!;
    await act(async () => trigger.click());
    expect(extract).toHaveBeenCalledWith("c");
    expect(useUi.getState().error).toContain("模型限流（429）");
    useUi.getState().clearError();
    await act(async () => trigger.click());
    expect(useUi.getState().notice).toBe("本次未新增长期记忆。");
    useUi.getState().clearNotice();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    useChat.getState().reset();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
