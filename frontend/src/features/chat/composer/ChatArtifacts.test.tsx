import {ChatMessageInput} from "@prism/ui";
import {useUi} from "../../../stores/ui";
import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../../../api";
import {useChat} from "../../../stores/chat";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {Artifact} from "../../../types";
import {ChatArtifacts} from "./ChatArtifacts";

/** 成果工作台按会话列出产物，按 Agent 浏览工作目录。 */

const mounted: {root: Root; container: HTMLElement}[] = [];

function artifact(index: number): Artifact {
  return {
    id: `artifact-${index}`,
    invocation_id: `inv-${index}`,
    run_id: `run-${index}`,
    tool_name: "browser.screenshot",
    path: `screenshots/octop-${index}.txt`,
    size_bytes: 10,
    sha256: "0".repeat(64),
    created_at: "2026-12-08T13:22:30Z",
  };
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
});

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

function Draft() {
  const input = useChat((state) => state.input);
  return (
    <div className="chat-workspace">
      <div className="composer">
        <ChatMessageInput value={input.replaceAll("\n", "<br>")} />
      </div>
    </div>
  );
}

async function renderDrawer() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <ChatArtifacts agentId="agent-1" conversationId="conv-1" busy={false} onReference={() => undefined} />
        <Draft />
      </PreferencesProvider>,
    );
  });
  return container;
}

describe("产物抽屉", () => {
  it("桌面端按工作区路径和产物版本定位文件", async () => {
    const invoke = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("__TAURI_INTERNALS__", {invoke});
    try {
      const item = artifact(1);
      const items = [{...artifact(0), path: item.path}, item];
      vi.spyOn(api, "artifacts").mockResolvedValue({items, total: 2, offset: 0, limit: 200});
      vi.spyOn(api, "workspaceChanges").mockResolvedValue({
        entries: [{path: "a/b.txt", size: 4, modified_at: item.created_at}],
        truncated: false,
      });
      vi.spyOn(api, "workspaceListing").mockResolvedValue({
        root: "prism",
        path: ".",
        entries: [],
        truncated: false,
      });
      const location = vi.spyOn(api, "artifactLocation").mockResolvedValue("inv-1/file.txt");
      const container = await renderDrawer();
      await act(async () => container.querySelector("button")!.click());
      expect(document.querySelectorAll('[aria-label="打开所在文件夹"]')).toHaveLength(2);
      const expand = Array.from(document.querySelectorAll("button")).find(
        (button) => button.textContent === "显示所有版本",
      );
      await act(async () => expand!.click());
      const buttons = document.querySelectorAll<HTMLButtonElement>('[aria-label="打开所在文件夹"]');
      expect(buttons).toHaveLength(3);
      await act(async () => buttons[0].click());
      await vi.waitFor(() =>
        expect(invoke).toHaveBeenCalledWith(
          "reveal_result_file",
          {agentId: "agent-1", path: "a/b.txt"},
          undefined,
        ),
      );
      await act(async () => buttons[1].click());
      expect(location).toHaveBeenCalledWith(item.id);
      await vi.waitFor(() =>
        expect(invoke).toHaveBeenCalledWith(
          "reveal_result_file",
          {agentId: null, path: "inv-1/file.txt"},
          undefined,
        ),
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("从文件树引用相对路径，保留已有草稿和本次变更标记", async () => {
    const path = "assets/base.css";
    vi.spyOn(api, "artifacts").mockResolvedValue({items: [], total: 0, offset: 0, limit: 200});
    vi.spyOn(api, "workspaceChanges").mockResolvedValue({
      entries: [{path, size: 4, modified_at: "2026-12-08T13:22:30Z"}],
      truncated: false,
    });
    vi.spyOn(api, "workspaceListing").mockImplementation(async (_, dir) => ({
      root: "prism",
      path: dir || ".",
      truncated: false,
      entries:
        dir === "assets"
          ? [{name: "base.css", path, type: "file" as const, size: 4}]
          : [{name: "assets", path: "assets", type: "dir" as const}],
    }));
    vi.spyOn(api, "workspaceFile").mockResolvedValue(new Blob(["body"]));
    const before = useChat.getState().input;
    try {
      useChat.getState().setInput("检查样式");
      const container = await renderDrawer();
      await act(async () => container.querySelector("button")!.click());
      const tab = Array.from(document.querySelectorAll<HTMLElement>('[role="tab"]')).find(
        (el) => el.textContent === "文件",
      );
      await act(async () => tab!.click());
      await act(async () => document.querySelector<HTMLElement>('[data-path="assets"]')!.click());
      const row = document.querySelector<HTMLElement>('[data-path="assets/base.css"]')!;
      expect(row.textContent).toContain("本次变更");
      await act(async () => row.click());
      const button = Array.from(
        document.querySelectorAll<HTMLButtonElement>(".ws-editor-actions button"),
      ).find((el) => el.textContent === "引用到对话");
      await act(async () => button!.click());
      const editor = container.querySelector<HTMLElement>('[contenteditable="true"]')!;
      await vi.waitFor(() => expect(document.activeElement).toBe(editor));
      expect(editor.textContent).toContain("@assets/base.css");
      expect(useUi.getState().notice).toContain("@assets/base.css");
      expect(useChat.getState().input).toBe("检查样式\n@assets/base.css ");
    } finally {
      useUi.getState().clearNotice();
      await act(async () => useChat.getState().setInput(before));
    }
  });
  it.each([0, 1, 2])("并排验收展示 %i 张图片对应的提示与选择器", async (count) => {
    vi.spyOn(api, "artifacts").mockResolvedValue({
      items: Array.from({length: count}, (_, i) => ({...artifact(i), path: `shot-${i}.png`})),
      total: count,
      offset: 0,
      limit: 200,
    });
    const container = await renderDrawer();
    await act(async () => container.querySelector("button")!.click());
    const tab = Array.from(document.querySelectorAll<HTMLElement>('[role="tab"]')).find(
      (el) => el.textContent === "并排验收",
    )!;
    await act(async () => tab.click());
    const pane = document.querySelector(".shot-compare")!;
    expect(pane.querySelectorAll(".shot-picker")).toHaveLength(count ? 2 : 0);
    expect(pane.textContent).toContain(count ? `${count} 张可选` : "暂无可对比的截图");
    expect(pane.textContent?.includes("再生成一张")).toBe(count === 1);
  });
  it("按 Agent 拉取并把分页结果全部列出来", async () => {
    // 205 条 = 一页 200 + 一页 5，正好验证「拉完所有页」而不是只渲染第一页。
    const all = Array.from({length: 205}, (_, index) => artifact(index));
    const listing = vi.spyOn(api, "artifacts").mockImplementation(async (params = {}) => {
      const offset = params.offset ?? 0;
      return {
        items: all.slice(offset, offset + (params.limit ?? 50)),
        total: all.length,
        limit: params.limit ?? 50,
        offset,
      };
    });
    // 「文件」页会顺带拉一次工作目录；这里只关心产物分页。
    vi.spyOn(api, "workspaceListing").mockResolvedValue({
      root: "prism",
      path: ".",
      entries: [],
      truncated: false,
    });
    vi.spyOn(api, "workspaceChanges").mockResolvedValue({
      run_id: "run-1",
      entries: [{path: "home.txt", size: 4, modified_at: "2026-12-08T13:22:30Z"}],
      truncated: false,
    });

    const container = await renderDrawer();
    await act(async () => {
      (container.querySelector("button") as HTMLButtonElement).click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(listing).toHaveBeenCalledWith(expect.objectContaining({conversation_id: "conv-1", offset: 0}));
    expect(listing).toHaveBeenCalledWith(expect.objectContaining({conversation_id: "conv-1", offset: 200}));
    expect(listing.mock.calls.every(([params]) => params?.agent_id === undefined)).toBe(true);
    expect(document.querySelectorAll(".artifact-drawer-item")).toHaveLength(205);
    expect(document.querySelector('[aria-label="打开所在文件夹"]')).toBeNull();
    expect(document.body.textContent).toContain("screenshots/octop-204.txt");
    // 标签上要有总数，避免「只显示了一部分」看不出来。
    expect(document.body.textContent).toContain("205");
    // 「本地文件」分区按本次运行的工作区改动展示（只展示，不作为输入）。
    expect(document.body.textContent).toContain("本地文件（本次运行）");
    expect(document.body.textContent).toContain("home.txt");
  });
});
