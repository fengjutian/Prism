import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {LiveBrowserPreview} from "./LiveBrowserPreview";

const {post} = vi.hoisted(() => ({post: vi.fn()}));
vi.mock("../../client/transport", () => ({
  request: post,
  authedInit: () => ({}),
  tokenStore: {get: () => ""},
}));
vi.mock("../../client/config", () => ({getApiBase: () => "/api/v1"}));
vi.mock("../../preferences/Preferences", () => ({usePreferences: () => ({t: (key: string) => key})}));
vi.mock("@shared/app/VisibleWatermark", () => ({VisibleWatermark: () => null}));

it.each([false, true])("gates interaction on a frame revision (%s)", async (enabled) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const revision = "a".repeat(64);
  vi.stubGlobal("fetch", async () => ({
    ok: true,
    status: 200,
    headers: {get: () => (enabled ? revision : null)},
    blob: async () => new Blob(),
  }));
  vi.stubGlobal(
    "URL",
    class extends URL {
      static override createObjectURL() {
        return "blob:test";
      }
      static override revokeObjectURL() {}
    },
  );
  const clipboard = {writeText: vi.fn(), readText: vi.fn().mockResolvedValue("中文")};
  const previous = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", {value: clipboard, configurable: true});
  post.mockResolvedValue({text: "selection"});
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () => root.render(<LiveBrowserPreview profile="test" />));
    const toggle = host.querySelector("button");
    expect(toggle?.disabled).toBe(!enabled);
    if (!enabled) return;
    await act(async () => toggle?.click());
    const surface = host.querySelector<HTMLButtonElement>("button[aria-label]");
    expect(surface).toBeTruthy();
    await act(async () => {
      surface?.click();
      for (const [key, ctrlKey] of [
        ["x", false],
        ["Enter", false],
        ["c", true],
        ["v", true],
      ] as const) {
        surface?.dispatchEvent(new KeyboardEvent("keydown", {key, ctrlKey, bubbles: true, cancelable: true}));
      }
    });
    expect(post.mock.calls.map((call) => JSON.parse(call[1].body))).toEqual([
      {revision, x: 0.5, y: 0.5},
      {revision, kind: "text", text: "x"},
      {revision, kind: "key", key: "Enter", shift: false},
      {revision, kind: "copy"},
      {revision, kind: "text", text: "中文"},
    ]);
    const button = (label: string) =>
      Array.from(host.querySelectorAll("button")).find((node) => node.textContent === label)!;
    await act(async () => button("开始录制").click());
    await act(async () => surface?.click());
    await act(async () => button("停止 · {0} 步").click());
    await act(async () => button("回放 {0} 步").click());
    expect(post.mock.calls.length).toBe(7);
    expect(post.mock.calls[6]).toEqual(expect.arrayContaining(["/browser/sessions/test/click"]));
    expect(clipboard.writeText).toHaveBeenCalledWith("selection");
    await act(async () => toggle?.click());
    expect(host.querySelector("button[aria-label]")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    if (previous) Object.defineProperty(navigator, "clipboard", previous);
    else Reflect.deleteProperty(navigator, "clipboard");
    vi.unstubAllGlobals();
    post.mockReset();
  }
});
