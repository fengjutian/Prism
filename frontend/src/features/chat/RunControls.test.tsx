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
    expect(host.textContent).toContain("检查报表");
    expect(host.textContent).not.toContain("旧步骤");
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
