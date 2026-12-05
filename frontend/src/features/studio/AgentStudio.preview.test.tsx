import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {MemoryRouter} from "react-router-dom";
import {PreferencesProvider} from "../../preferences/Preferences";
import {useWorkspace} from "../../stores/workspace";
import {useAuth} from "../../stores/auth";
import {api} from "../../api";
import type {Agent} from "../../types";
import {AgentStudio} from "./AgentStudio";

/**
 * 预览输入框的两条硬性质：
 * 1. 点「发送」必须真的走到运行时（不是只改本地状态）；
 * 2. 中文输入法用 Enter 确认候选时不能发送——否则每选一次词就发一条半截消息。
 *
 * 用真实 AgentStudio + mock 掉传输层，避免只测一个抽出来的纯函数。
 */

const {streamSpy} = vi.hoisted(() => ({
  streamSpy: vi.fn(async (..._args: unknown[]) => {
    /* 不发请求 */
  }),
}));

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof import("../../api")>("../../api");
  return {...actual, sendMessageStream: streamSpy};
});

const agent: Agent = {
  id: "agent-1",
  name: "写作助手",
  description: "",
  system_prompt: "p",
  model: "gpt-4o-mini",
  supports_image_input: false,
  skill_names: [],
  secret_names: [],
  welcome_message: null,
  quick_prompts: [],
  avatar_sha256: null,
  avatar_content_type: null,
  avatar_updated_at: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const mounted: {root: Root; container: HTMLElement}[] = [];

function page<T>(items: T[]): {items: T[]; total: number; limit: number; offset: number} {
  return {items, total: items.length, limit: 50, offset: 0};
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.spyOn(api, "skills").mockResolvedValue(page([]));
  vi.spyOn(api, "secrets").mockResolvedValue([]);
  vi.spyOn(api, "enabledModels").mockResolvedValue({models: ["gpt-4o-mini"]});
  vi.spyOn(api, "agentTools").mockResolvedValue(page([]));
  vi.spyOn(api, "runs").mockResolvedValue(page([]));
  vi.spyOn(api, "agentVersions").mockResolvedValue([]);
  vi.spyOn(api, "agentReleases").mockResolvedValue([]);
  vi.spyOn(api, "createConversation").mockResolvedValue({id: "conv-1"} as never);
  useWorkspace.setState({agents: [agent], activeAgentId: agent.id, loading: false, loaded: true});
  useAuth.setState({
    me: {
      key_id: "local:test",
      name: "test",
      role: "admin",
      permissions: ["read", "write:agents", "invoke:tools"],
      auth_method: "password",
      platform_admin: false,
      system_prompt_max_chars: 48000,
    } as never,
  });
});

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
  streamSpy.mockClear();
  useAuth.setState({me: null});
});

function typeInto(textarea: HTMLTextAreaElement, text: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
  setter?.call(textarea, text);
  textarea.dispatchEvent(new Event("input", {bubbles: true}));
}

async function render(): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={["/studio"]}>
        <PreferencesProvider>
          <AgentStudio />
        </PreferencesProvider>
      </MemoryRouter>,
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return container;
}

function sendButton(container: HTMLElement): HTMLButtonElement | undefined {
  return ([...container.querySelectorAll("button")] as HTMLButtonElement[]).find(
    (button) => button.getAttribute("aria-label") === "发送",
  );
}

describe("预览发送路径", () => {
  it("点击发送按钮会真的调用运行时", async () => {
    const container = await render();
    const textarea = container.querySelector(".studio-composer textarea") as HTMLTextAreaElement;
    await act(async () => {
      typeInto(textarea, "你好");
    });
    const button = sendButton(container);
    expect(button?.disabled).toBe(false);

    await act(async () => {
      button?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(streamSpy).toHaveBeenCalledTimes(1);
    expect(container.querySelectorAll(".studio-message").length).toBe(1);
  });

  it("IME 选词确认时按 Enter 不发送", async () => {
    const container = await render();
    const textarea = container.querySelector(".studio-composer textarea") as HTMLTextAreaElement;
    await act(async () => {
      typeInto(textarea, "你好");
    });

    await act(async () => {
      const event = new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true});
      Object.defineProperty(event, "isComposing", {value: true});
      textarea.dispatchEvent(event);
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(streamSpy).not.toHaveBeenCalled();
  });
});
