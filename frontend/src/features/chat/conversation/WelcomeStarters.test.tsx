import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import type {Agent} from "../../../types";
import {WelcomeStarters} from "./WelcomeStarters";

vi.mock("../../../preferences/Preferences", () => ({usePreferences: () => ({t: (text: string) => text})}));

it("shows role starters, preserves drafts and prioritizes configured prompts", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  const root = createRoot(host);
  const setInput = vi.fn();
  const render = (agent: Partial<Agent>) =>
    act(async () => {
      root.render(<WelcomeStarters agent={agent as Agent} input="草稿" setInput={setInput} />);
    });
  try {
    await render({name: "心理学家"});
    expect(host.querySelectorAll(".chat-quick-prompt")).toHaveLength(6);
    for (const card of host.querySelectorAll<HTMLButtonElement>(".chat-quick-prompt")) {
      expect(card.title.length).toBeGreaterThan(80);
    }
    expect(host.textContent).toContain("梳理情绪");
    const first = host.querySelector<HTMLButtonElement>(".chat-quick-prompt")!;
    await act(async () => first.click());
    expect(setInput).toHaveBeenCalledWith(`草稿\n${first.title}`);
    await render({name: "助手", quick_prompts: []});
    expect(host.textContent).toContain("理清思路");
    for (const card of host.querySelectorAll<HTMLButtonElement>(".chat-quick-prompt")) {
      expect(card.title.length).toBeGreaterThan(80);
    }
    await render({name: "心理学家", quick_prompts: [{title: "自定义", prompt: "你好"}]});
    expect(host.textContent).toBe("自定义");
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});
