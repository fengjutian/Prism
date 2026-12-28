import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {request} from "../../../api";
import {PauseControl} from "./RunCenter";

vi.mock("../../../api", () => ({request: vi.fn(), api: {}}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({language: "zh", t: (text: string) => text}),
}));
vi.mock("../../../stores/chat", () => ({useChat: vi.fn()}));

it("only recovers on click and keeps manual recovery on failure", async () => {
  const container = document.createElement("div");
  const root = createRoot(container);
  vi.mocked(request).mockImplementation(async (url) => {
    if (url.endsWith("/recover")) throw new Error("offline");
    return {state: "recoverable"};
  });
  try {
    await act(async () => root.render(<PauseControl id="conversation" runId="run" />));
    expect(vi.mocked(request).mock.calls.every(([url]) => url.endsWith("/pause"))).toBe(true);
    expect(container.textContent).toContain("断点续跑");
    await act(async () => container.querySelector("button")?.click());
    const attempts = vi.mocked(request).mock.calls.filter(([url]) => url.endsWith("/recover"));
    expect(attempts).toEqual([["/conversations/conversation/runs/run/recover", {method: "POST"}]]);
    expect(container.textContent).toContain("断点续跑");
  } finally {
    await act(async () => root.unmount());
  }
});
