import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api, request} from "../../../api";
import type {Conversation} from "../../../types";
import {CanvasFiles} from "../canvas/CanvasFiles";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {answerWith} from "../agents/ModelCompare";
import {cleanLocal} from "./projectState";
vi.mock("../../../api", async (original) => ({
  ...(await original<typeof import("../../../api")>()),
  request: vi.fn(),
}));
(globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;

it("preserves both files on a conflicting canvas save", async () => {
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const files = [
    {name: "a.md", text: "# Hello"},
    {name: "b.md", text: "second"},
  ];
  vi.mocked(request).mockResolvedValueOnce({revision: 1, files}).mockRejectedValueOnce(new Error("409"));
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <CanvasFiles id="c" storageKey="key" agent="a" messages={[]} close={vi.fn()} />
        </PreferencesProvider>,
      ),
    );
    const click = async (label: string) =>
      act(async () => {
        const btn = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
        expect(btn).toBeDefined();
        btn?.click();
      });
    await click("Markdown 实时预览");
    expect(host.querySelector(".canvas-markdown")?.textContent).toContain("Hello");
    expect(host.querySelector("textarea")?.closest("[hidden]")).toBeTruthy();
    await click("返回编辑");
    expect(host.querySelector(".canvas-markdown")).toBeNull();
    const area = host.querySelector("textarea");
    expect(area?.closest("[hidden]")).toBeNull();
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(area, "changed");
      area?.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await click("b.md");
    expect(host.querySelector("textarea")?.value).toBe("second");
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 650));
    });
    expect(host.textContent).toContain("重试同步");
    const saved = {revision: 1, files: [{name: "a.md", text: "changed"}, files[1]]};
    expect(JSON.parse(localStorage.getItem("key:pending") ?? "null")).toEqual(saved);
    expect(request).toHaveBeenCalledWith("/conversations/c/canvas", {
      method: "PUT",
      body: JSON.stringify(saved),
    });
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
    localStorage.removeItem("key:pending");
    vi.restoreAllMocks();
  }
});
it("keeps successful results when a second model fails", async () => {
  try {
    vi.spyOn(api, "createConversation")
      .mockResolvedValueOnce({id: "id", model: "m", mode: "ask"} as Conversation)
      .mockRejectedValueOnce(new Error("offline"));
    vi.spyOn(api, "sendMessage").mockResolvedValueOnce({assistant_message: {content: "answer"}} as Awaited<
      ReturnType<typeof api.sendMessage>
    >);
    const rows = await Promise.all(["m", "n"].map((model) => answerWith("a", model, "question")));
    expect(rows[0]?.text).toBe("answer");
    expect(rows[1]?.error).toContain("offline");
    expect(api.sendMessage).toHaveBeenCalledTimes(1);
  } finally {
    vi.restoreAllMocks();
  }
});
it("removes only the deleted conversation's marks", () => {
  const key = "prism:marks:u";
  localStorage.setItem(key, JSON.stringify([{cid: "a"}, {cid: "b"}]));
  cleanLocal("u", "a");
  expect(localStorage.getItem(key)).toBe(JSON.stringify([{cid: "b"}]));
  localStorage.removeItem(key);
});
