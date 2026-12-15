import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {Artifact} from "../../../types";
import {ChatArtifacts} from "./ChatArtifacts";

/** 会话产物抽屉：按 Agent（而不是会话）列出**全部**产物。 */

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

async function renderDrawer() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <ChatArtifacts agentId="agent-1" conversationId="conv-1" busy={false} onReference={() => undefined} />
      </PreferencesProvider>,
    );
  });
  return container;
}

describe("产物抽屉", () => {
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
    expect(document.body.textContent).toContain("screenshots/octop-204.txt");
    // 标签上要有总数，避免「只显示了一部分」看不出来。
    expect(document.body.textContent).toContain("205");
    // 「本地文件」分区按本次运行的工作区改动展示（只展示，不作为输入）。
    expect(document.body.textContent).toContain("本地文件（本次运行）");
    expect(document.body.textContent).toContain("home.txt");
  });
});
