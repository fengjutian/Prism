import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import * as client from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {RunFilePreview} from "./RunEvidence";

it("reserves the slide area through slow loading, retry and PDF opening", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.useFakeTimers();
  const root = createRoot(document.createElement("div"));
  let rejectRequest!: (error: Error) => void;
  const request = new Promise<Blob>((_, reject) => {
    rejectRequest = reject;
  });
  const fetch = vi
    .spyOn(client, "fetchArtifactBlob")
    .mockReturnValueOnce(request)
    .mockResolvedValue(new Blob(["pdf"], {type: "application/pdf"}));
  vi.stubGlobal(
    "URL",
    class extends URL {
      static override createObjectURL = vi.fn(() => "blob:slides");
      static override revokeObjectURL = vi.fn();
    },
  );
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunFilePreview id="deck" filename="slides.PPTX" close={vi.fn()} />
        </PreferencesProvider>,
      ),
    );
    const area = document.querySelector(".ppt-preview-area");
    expect(area?.querySelector(".ui-spin[role=status]")).toBeTruthy();
    expect(area?.textContent).toContain("正在准备 PPT 预览");
    await act(async () => {
      vi.advanceTimersByTime(10000);
    });
    expect(area?.querySelector('[role="timer"]')?.textContent).toContain("10");
    expect(area?.textContent).toContain("仍在处理中");
    await act(async () => rejectRequest(new Error()));
    expect(area?.querySelector('[role="alert"]')).toBeTruthy();
    await act(async () => area?.querySelector("button")?.click());
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(area?.textContent).toContain("正在打开演示文稿");
    await act(async () => {
      area?.querySelector("iframe")?.dispatchEvent(new Event("load"));
    });
    expect(area?.querySelector('[role="timer"]')).toBeNull();
    expect(area?.querySelector(".ui-spin")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
