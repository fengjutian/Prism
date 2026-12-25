import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {ToolCatalogPanel} from "./ToolCatalogPanel";

it("shows a loading card while tool catalogs load", async () => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  vi.spyOn(api, "toolCatalogs").mockImplementation(async () => {
    await gate;
    return [];
  });
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <ToolCatalogPanel agents={[]} canManage canApply />
        </PreferencesProvider>,
      ),
    );
    expect(host.textContent).toContain("工具目录");
    expect(host.textContent).toContain("加载中…");

    await act(async () => release());
    expect(host.textContent).not.toContain("加载中…");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
