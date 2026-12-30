import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {encodeStreamLog} from "../../../stores/chat";
import {StreamLogBlock} from "./ChatMessages";

it("shows the latest PPT stage even when the stream merges progress lines", () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const logs = [encodeStreamLog("ppt.create_deck", "stdout", "progress:build:1:20progress:review:17:20")];
  try {
    act(() =>
      root.render(
        <PreferencesProvider>
          <StreamLogBlock logs={logs} />
        </PreferencesProvider>,
      ),
    );
    expect(host.textContent).toContain("渲染检查 · 17/20 页");
    expect(host.textContent).not.toContain("progress:");
  } finally {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  }
});
