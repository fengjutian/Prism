import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {WorkspaceBrowser} from "./WorkspaceBrowser";

/** 工作目录浏览器：列目录、进文件夹、图片预览。 */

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

describe("工作目录浏览器", () => {
  it("列出根目录，点文件夹进入下一层", async () => {
    const listing = vi.spyOn(api, "workspaceListing").mockResolvedValue({
      root: "prism",
      path: ".",
      entries: [
        {name: "assets", path: "assets", type: "dir"},
        {name: "home.txt", path: "home.txt", type: "file", size: 2048},
        {name: "shot.png", path: "shot.png", type: "file", size: 1024},
      ],
      truncated: false,
    });
    vi.spyOn(api, "workspaceFile").mockResolvedValue(new Blob(["png"], {type: "image/png"}));

    const container = await renderBrowser();
    expect(listing).toHaveBeenCalledWith("agent-1", "");
    expect(container.textContent).toContain("assets");
    expect(container.textContent).toContain("home.txt");
    expect(container.textContent).toContain("2.0 KB");

    await act(async () => {
      (container.querySelector("button.workspace-name") as HTMLButtonElement).click();
    });
    await flush();
    expect(listing).toHaveBeenLastCalledWith("agent-1", "assets");
  });

  it("图片点「预览」直接出大图", async () => {
    vi.spyOn(api, "workspaceListing").mockResolvedValue({
      root: "prism",
      path: ".",
      entries: [{name: "shot.png", path: "shot.png", type: "file", size: 1024}],
      truncated: false,
    });
    const content = vi
      .spyOn(api, "workspaceFile")
      .mockResolvedValue(new Blob(["png"], {type: "image/png"}));

    const container = await renderBrowser();
    const preview = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "预览",
    ) as HTMLButtonElement;
    expect(preview).toBeTruthy();
    await act(async () => {
      preview.click();
    });
    await flush();

    expect(content).toHaveBeenCalledWith("agent-1", "shot.png");
    const image = document.querySelector(".artifact-image-large") as HTMLImageElement;
    expect(image?.getAttribute("src")).toBe("blob:workspace-image");
  });
});
