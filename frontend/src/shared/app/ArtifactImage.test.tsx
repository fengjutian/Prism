import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import type {Artifact} from "../../types";
import {ArtifactThumbnail} from "./ArtifactImage";

/** 图片产物：取回字节 → object URL → 直接渲染，不需要先下载。 */

const mounted: {root: Root; container: HTMLElement}[] = [];

const artifact: Artifact = {
  id: "artifact-image",
  invocation_id: "inv-1",
  run_id: "run-1",
  tool_name: "browser.screenshot",
  path: "screenshots/octop-1.png",
  size_bytes: 1024,
  sha256: "0".repeat(64),
  created_at: "2026-12-08T13:22:30Z",
};

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  Object.defineProperty(URL, "createObjectURL", {
    value: vi.fn(() => "blob:artifact-image"),
    configurable: true,
    writable: true,
  });
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.spyOn(api, "artifactContent").mockResolvedValue(new Blob(["png"], {type: "image/png"}));
});

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

async function renderThumbnail(onOpen = vi.fn()) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <ArtifactThumbnail artifact={artifact} onOpen={onOpen} />
      </PreferencesProvider>,
    );
  });
  await act(async () => {
    await Promise.resolve();
  });
  return {container, onOpen};
}

describe("图片产物缩略图", () => {
  it("取回字节后渲染图片，点一下打开大图", async () => {
    const {container, onOpen} = await renderThumbnail();
    expect(api.artifactContent).toHaveBeenCalledWith("artifact-image");
    const image = container.querySelector("img");
    expect(image?.getAttribute("src")).toBe("blob:artifact-image");
    const button = container.querySelector("button.artifact-thumb") as HTMLButtonElement;
    expect(button).not.toBeNull();
    await act(async () => {
      button.click();
    });
    expect(onOpen).toHaveBeenCalled();
  });
});
