import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {WorkspaceBrowser} from "./WorkspaceBrowser";

/** 工作目录资源管理器：按需展开的树、文本编辑器、图片预览。 */

// Monaco 在 jsdom 里跑不起来；这里只验证「选中文件 → 把内容喂给编辑器」。
vi.mock("./WorkspaceFileEditor", () => ({
  default: ({value}: {value: string}) => <div data-testid="workspace-editor">{value}</div>,
}));

// 预览构造器单独测（见 htmlPreview.test.ts）；这里只验证切换和 iframe 接线。
vi.mock("./htmlPreview", () => ({
  buildWorkspaceHtmlPreview: async () => "<html><body>rendered preview</body></html>",
}));

const mounted: {root: Root; container: HTMLElement}[] = [];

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
  Object.defineProperty(URL, "createObjectURL", {
    value: vi.fn(() => "blob:workspace-image"),
    configurable: true,
    writable: true,
  });
  Object.defineProperty(URL, "revokeObjectURL", {value: vi.fn(), configurable: true, writable: true});
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
});

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

async function flush() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

async function renderBrowser() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <WorkspaceBrowser agentId="agent-1" />
      </PreferencesProvider>,
    );
  });
  await flush();
  return container;
}

describe("工作目录资源管理器", () => {
  it("根目录按需展开：点文件夹才去拉下一层", async () => {
    const listing = vi
      .spyOn(api, "workspaceListing")
      .mockImplementation(async (_agentId: string, path = "") => {
        if (path === "assets") {
          return {
            root: "prism",
            path: "assets",
            entries: [{name: "logo.svg", path: "assets/logo.svg", type: "file" as const, size: 512}],
            truncated: false,
          };
        }
        return {
          root: "prism",
          path: ".",
          entries: [
            {name: "assets", path: "assets", type: "dir" as const},
            {name: "home.txt", path: "home.txt", type: "file" as const, size: 2048},
          ],
          truncated: false,
        };
      });

    const container = await renderBrowser();
    expect(listing).toHaveBeenCalledWith("agent-1", "");
    expect(container.textContent).toContain("assets");
    expect(container.textContent).toContain("home.txt");
    // 收起状态下不该预先请求子目录。
    expect(listing).toHaveBeenCalledTimes(1);

    await act(async () => {
      (container.querySelector('[data-path="assets"]') as HTMLElement).click();
    });
    await flush();
    expect(listing).toHaveBeenLastCalledWith("agent-1", "assets");
    expect(container.textContent).toContain("logo.svg");
  });

  it("选中图片直接预览大图", async () => {
    vi.spyOn(api, "workspaceListing").mockResolvedValue({
      root: "prism",
      path: ".",
      entries: [{name: "shot.png", path: "shot.png", type: "file", size: 1024}],
      truncated: false,
    });
    const content = vi.spyOn(api, "workspaceFile").mockResolvedValue(new Blob(["png"], {type: "image/png"}));

    const container = await renderBrowser();
    await act(async () => {
      (container.querySelector('[data-path="shot.png"]') as HTMLElement).click();
    });
    await flush();

    expect(content).toHaveBeenCalledWith("agent-1", "shot.png");
    const image = document.querySelector(".artifact-image-large") as HTMLImageElement;
    expect(image?.getAttribute("src")).toBe("blob:workspace-image");
  });

  it("选中文本文件用只读编辑器打开", async () => {
    vi.spyOn(api, "workspaceListing").mockResolvedValue({
      root: "prism",
      path: ".",
      entries: [{name: "readme.md", path: "readme.md", type: "file", size: 12}],
      truncated: false,
    });
    vi.spyOn(api, "workspaceFile").mockResolvedValue(new Blob(["# hello"], {type: "text/markdown"}));

    const container = await renderBrowser();
    await act(async () => {
      (container.querySelector('[data-path="readme.md"]') as HTMLElement).click();
    });
    await flush();
    await flush();

    expect(document.querySelector('[data-testid="workspace-editor"]')?.textContent).toBe("# hello");
    expect(document.body.textContent).toContain("Markdown");
  });

  it("HTML 可以在源码和浏览器预览之间切换", async () => {
    vi.spyOn(api, "workspaceListing").mockResolvedValue({
      root: "prism",
      path: ".",
      entries: [{name: "page.html", path: "page.html", type: "file", size: 40}],
      truncated: false,
    });
    vi.spyOn(api, "workspaceFile").mockResolvedValue(
      new Blob(["<html><body>source</body></html>"], {type: "text/html"}),
    );

    const container = await renderBrowser();
    await act(async () => {
      (container.querySelector('[data-path="page.html"]') as HTMLElement).click();
    });
    await flush();
    await flush();

    const previewButton = [...container.querySelectorAll(".ws-view-toggle button")].find(
      (button) => button.textContent?.trim() === "预览",
    ) as HTMLButtonElement;
    expect(previewButton).toBeTruthy();
    await act(async () => {
      previewButton.click();
    });
    await flush();
    await flush();

    const frame = document.querySelector(".ws-preview-frame") as HTMLIFrameElement;
    expect(frame).toBeTruthy();
    expect(frame.getAttribute("srcdoc")).toContain("rendered preview");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts allow-popups");

    const codeButton = [...container.querySelectorAll(".ws-view-toggle button")].find(
      (button) => button.textContent?.trim() === "代码",
    ) as HTMLButtonElement;
    await act(async () => {
      codeButton.click();
    });
    await flush();
    expect(document.querySelector(".ws-preview-frame")).toBeNull();
    expect(document.querySelector('[data-testid="workspace-editor"]')?.textContent).toContain("source");
  });
});
