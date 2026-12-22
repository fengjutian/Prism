import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {request} from "../../api";
import {PauseControl} from "./RunCenter";

vi.mock("../../api", () => ({request: vi.fn(), api: {}}));
vi.mock("../../preferences/Preferences", () => ({usePreferences: () => ({language: "zh"})}));
vi.mock("../../stores/chat", () => ({useChat: vi.fn()}));

it("attempts a recoverable run once and keeps manual recovery on failure", async () => {
  const container = document.createElement("div");
  const root = createRoot(container);
  vi.mocked(request).mockImplementation(async (url) => {
    if (url.endsWith("/recover")) throw new Error("offline");
    return {state: "recoverable"};
  });
  try {
    await act(async () => root.render(<PauseControl id="conversation" runId="run" />));
    const attempts = vi.mocked(request).mock.calls.filter(([url]) => url.endsWith("/recover"));
    expect(attempts).toEqual([["/conversations/conversation/runs/run/recover", {method: "POST"}]]);
    expect(container.textContent).toContain("断点续跑");
  } finally {
    await act(async () => root.unmount());
  }
});
