import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {MemoryLayers} from "./MemoryLayers";

it("shows a loading state instead of an empty history while layers load", async () => {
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
  vi.spyOn(api, "memoryEpisodes").mockImplementation(async () => {
    await gate;
    return {items: [], total: 0};
  });
  vi.spyOn(api, "memoryJournal").mockResolvedValue({items: [], total: 0});
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryLayers agentId="a1" />
        </PreferencesProvider>,
      ),
    );
    expect(host.textContent).toContain("加载中…");
    expect(host.textContent).not.toContain("还没有情景记录");

    await act(async () => release());
    expect(host.textContent).not.toContain("加载中…");
    expect(host.textContent).toContain("还没有情景记录");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
