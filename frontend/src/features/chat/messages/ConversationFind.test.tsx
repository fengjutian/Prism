import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import type {Conversation, Message} from "../../../types";
import {ConversationFind} from "./ConversationFind";

it("searches the active conversation, wraps, filters and appends a quote without sending", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const messages = [
    {id: "u", conversation_id: "a", content: "Question AI", role: "user"},
    {id: "r", conversation_id: "a", content: "Answer ai", role: "assistant"},
    {id: "x", conversation_id: "b", content: "other ai", role: "user"},
  ] as Message[];
  const click = (label: string) =>
    act(async () => {
      const b = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
      expect(b).toBeTruthy();
      b?.click();
    });
  try {
    useChat.setState({input: "draft", conversation: {id: "a"} as Conversation});
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <ConversationFind id="a" messages={messages} prefix="test" />
          <div id="test-u" />
          <div id="test-r" />
        </PreferencesProvider>,
      ),
    );
    await act(async () => {
      document.dispatchEvent(new KeyboardEvent("keydown", {key: "f", ctrlKey: true}));
    });
    const input = host.querySelector("input") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "ai");
      input.dispatchEvent(new Event("input", {bubbles: true}));
    });
    expect(host.textContent).toContain("1 / 2");
    expect(host.querySelector(".chat-find-target")?.id).toBe("test-u");
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", shiftKey: true, bubbles: true}));
    });
    expect(host.querySelector(".chat-find-target")?.id).toBe("test-r");
    await click("回答");
    expect(host.textContent).toContain("1 / 1");
    await click("引用片段");
    expect(useChat.getState().input).toBe("draft\n> Answer ai\n\n");
    expect(host.querySelector(".chat-find-target")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    useChat.getState().reset();
    vi.unstubAllGlobals();
  }
});
