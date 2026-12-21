import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {MemoryRouter, useLocation} from "react-router-dom";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {api} from "../../../api";
import {useUi} from "../../../stores/ui";
import type {KnowledgeBase} from "../../../types";
import {ChatComposer} from "./ChatComposer";

/** 会话工具栏：模型下拉与知识库多选。 */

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
  // Base UI 的浮层用得到的两个观察者，jsdom 里没有
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.spyOn(api, "enabledModels").mockResolvedValue({
    models: ["gpt-4o-mini", "local:minimax:MiniMax-M3.1-Flash"],
  });
  vi.spyOn(api, "voiceStatus").mockResolvedValue({
    configured: false,
    stt_configured: false,
    tts_configured: false,
    stt_model: "",
    tts_model: "",
    tts_voice: "",
  });
  vi.spyOn(api, "knowledgeBases").mockResolvedValue(
    page<KnowledgeBase>([
      {
        id: "kb-1",
        name: "运维手册",
        description: "",
        embedding_model: "local-hash-v1",
        allowed_agent_ids: [],
        chunk_count: 12,
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: "kb-2",
        name: "会议纪要",
        description: "",
        embedding_model: "local-hash-v1",
        allowed_agent_ids: [],
        chunk_count: 3,
        created_at: "2026-01-01T00:00:00Z",
      },
    ]),
  );
});

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

/** 路由探针：输入框里的「终端」入口是靠 navigate 跳转的，得能看到落点。 */
function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location">{location.pathname}</span>;
}

async function renderComposer(overrides: Partial<Parameters<typeof ChatComposer>[0]> = {}): Promise<{
  container: HTMLElement;
  changeModel: ReturnType<typeof vi.fn>;
  changeKnowledgeBases: ReturnType<typeof vi.fn>;
}> {
  const changeModel = vi.fn();
  const changeKnowledgeBases = vi.fn();
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <MemoryRouter>
        <LocationProbe />
        <PreferencesProvider>
          <ChatComposer
            input=""
            busy={false}
            mode="craft"
            changeMode={() => undefined}
            supportsImages={false}
            setInput={() => undefined}
            send={async () => true}
            addConversation={async () => undefined}
            model=""
            agentModel="gpt-4o-mini"
            changeModel={changeModel}
            knowledgeBaseIds={[]}
            changeKnowledgeBases={changeKnowledgeBases}
            {...overrides}
          />
        </PreferencesProvider>
      </MemoryRouter>,
    );
  });
  // 目录请求是异步的，再冲一轮微任务让列表落到 state 里
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {container, changeModel, changeKnowledgeBases};
}

describe("聊天输入框粘贴", () => {
  function paste(container: HTMLElement, files: File[]) {
    const event = new Event("paste", {bubbles: true, cancelable: true});
    Object.defineProperty(event, "clipboardData", {value: {files, getData: () => ""}});
    act(() => {
      container.querySelector("[contenteditable]")!.dispatchEvent(event);
    });
    return event.defaultPrevented;
  }

  it("截图作为附件加入，普通文字仍由编辑器处理", async () => {
    const {container} = await renderComposer({supportsImages: true});
    expect(paste(container, [])).toBe(false);
    expect(paste(container, [new File(["png"], "image.png", {type: "image/png"})])).toBe(true);
    expect(container.querySelector(".composer-attachments")?.textContent).toContain("image.png");
    expect(container.querySelector("[contenteditable] img")).toBeNull();
  });

  it("模型不支持图片时提示错误并阻止原图插入", async () => {
    const {container} = await renderComposer();
    expect(paste(container, [new File(["png"], "image.png", {type: "image/png"})])).toBe(true);
    try {
      expect(useUi.getState().notice).toContain("当前模型未启用图片输入");
      expect(container.textContent).not.toContain("当前模型未启用图片输入");
      expect(container.querySelector(".composer [role=alert]")).toBeNull();
    } finally {
      useUi.getState().clearNotice();
    }
  });
});

describe("ChatComposer 的会话工具栏", () => {
  it("渲染模型下拉与知识库入口", async () => {
    const {container} = await renderComposer();
    expect(container.querySelector('button[aria-label="知识库"]')).not.toBeNull();
    expect(container.querySelector('[aria-label="模型"]')).not.toBeNull();
    expect(container.textContent).toContain("跟随 Agent · gpt-4o-mini");
  });

  it("工作目录入口展示当前路径并触发选择", async () => {
    const choose = vi.fn();
    const remove = vi.fn();
    const {container} = await renderComposer({
      workDirectory: "D:/github/example",
      onChooseWorkDirectory: choose,
      onRemoveWorkDirectory: remove,
    });
    const trigger = container.querySelector('button[aria-label="选择工作目录"]') as HTMLButtonElement;
    const path = container.querySelector(".composer-workdir-path");
    expect(trigger.title).toContain("D:/github/example");
    expect(path?.textContent).toBe("D:/github/example");
    expect(path?.nextElementSibling?.getAttribute("aria-label")).toBe("消息");
    await act(async () => trigger.click());
    expect(choose).toHaveBeenCalledOnce();
    await act(async () =>
      (container.querySelector('button[aria-label="移除工作目录"]') as HTMLButtonElement).click(),
    );
    expect(remove).toHaveBeenCalledOnce();
  });

  it("打开知识库浮层能看到库列表和片段数", async () => {
    const {container} = await renderComposer();
    const trigger = container.querySelector('button[aria-label="知识库"]') as HTMLElement;
    await act(async () => {
      trigger.click();
    });
    const popup = document.querySelector(".composer-kb-popup");
    expect(popup).not.toBeNull();
    expect(popup?.textContent).toContain("运维手册");
    expect(popup?.textContent).toContain("会议纪要");
    expect(popup?.textContent).toContain("12 个片段");
  });

  it("勾选知识库会把完整列表写回", async () => {
    const {changeKnowledgeBases} = await renderComposer({knowledgeBaseIds: ["kb-1"]});
    const trigger = document.querySelector('button[aria-label="知识库"]') as HTMLElement;
    await act(async () => {
      trigger.click();
    });
    const boxes = [...document.querySelectorAll<HTMLInputElement>(".composer-kb-item input")];
    expect(boxes).toHaveLength(2);
    expect(boxes[0].checked).toBe(true);
    await act(async () => {
      boxes[1].click();
    });
    expect(changeKnowledgeBases).toHaveBeenCalledWith(["kb-1", "kb-2"]);
    await act(async () => {
      boxes[0].click();
    });
    expect(changeKnowledgeBases).toHaveBeenLastCalledWith(["kb-2"]);
  });

  it("显示当前文档筛选并可清除", async () => {
    const changeKnowledgeFilters = vi.fn();
    const {container} = await renderComposer({
      knowledgeFilters: {category: "财务", source: "手册"},
      changeKnowledgeFilters,
    });
    expect(container.querySelector('[aria-label="已启用文档筛选"]')).not.toBeNull();
    const trigger = container.querySelector('button[aria-label="知识库"]') as HTMLElement;
    await act(async () => {
      trigger.click();
    });
    const filters = document.querySelector(".composer-kb-filters");
    const inputs = filters?.querySelectorAll("input");
    expect(inputs?.[0].value).toBe("财务");
    expect(inputs?.[1].value).toBe("手册");
    const clear = Array.from(filters?.querySelectorAll("button") ?? []).find(
      (button) => button.textContent === "清除筛选",
    );
    await act(async () => {
      clear?.click();
    });
    expect(changeKnowledgeFilters).toHaveBeenCalledWith({});
  });

  it("已挂载的库以标签展示，可以移除", async () => {
    const {container, changeKnowledgeBases} = await renderComposer({knowledgeBaseIds: ["kb-1"]});
    const chips = container.querySelector(".composer-kb-chips");
    expect(chips?.textContent).toContain("运维手册");
    const remove = container.querySelector('button[aria-label="移除知识库 运维手册"]') as HTMLElement;
    await act(async () => {
      remove.click();
    });
    expect(changeKnowledgeBases).toHaveBeenCalledWith([]);
  });

  it("发送区带终端入口，点了去终端页", async () => {
    const {container} = await renderComposer();
    const terminal = container.querySelector('button[aria-label="终端"]') as HTMLElement;
    expect(terminal).not.toBeNull();
    expect(terminal.getAttribute("title")).toBe("打开终端");
    // 它和发送按钮是同一个动作组，不能被 margin-inline-start:auto 推到左边去
    expect(terminal.closest(".composer-send-group")).not.toBeNull();
    expect(container.querySelector('[data-testid="location"]')?.textContent).toBe("/");
    await act(async () => {
      terminal.click();
    });
    expect(container.querySelector('[data-testid="location"]')?.textContent).toBe("/terminal");
  });
});
