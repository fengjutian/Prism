import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {WordPreviewLoading} from "./WordPreviewLoading";

vi.mock("../../../../preferences/Preferences", () => ({
  usePreferences: () => ({t: (s: string, value: string) => s.replace("{0}", value)}),
}));

it("keeps elapsed time across stages and resets it for a fresh preview", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<WordPreviewLoading stage="fetch" excerpt="Draft" />));
    expect(host.querySelector("p")?.textContent).toBe("Draft");
    await act(async () => {
      vi.advanceTimersByTime(10000);
    });
    expect(host.querySelector('[role="timer"]')?.textContent).toContain("10");
    expect(host.querySelector('[role="status"]')?.textContent).toContain("仍在处理");
    await act(async () => root.render(<WordPreviewLoading stage="parse" excerpt="Draft" />));
    expect(host.textContent).toContain("PDF");
    expect(host.textContent).toContain("10");
    await act(async () => root.render(<WordPreviewLoading key="retry" stage="fetch" />));
    expect(host.querySelector(".ws-placeholder")).toBeTruthy();
    expect(host.textContent).not.toContain("10");
  } finally {
    await act(async () => root.unmount());
    vi.useRealTimers();
  }
});
