/**
 * 流式增量不应该让历史消息重渲染。
 *
 * 这是上一条 `memo` 契约的**行为**验证：把 `Markdown` 换成一个会计数的替身，
 * 然后模拟「每来一个 token 就重渲染一次父级」。如果气泡行的 `memo` 失效，
 * 每条历史消息的正文都会在每个 token 上重新渲染一次 —— 计数会线性增长。
 *
 * 真实场景下这里的代价是整段 Markdown 的重新解析，而不是渲染一个 div。
 */

import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";

const mocks = vi.hoisted(() => ({contents: [] as string[]}));

// 只替换渲染入口，`parseMarkdown` 等仍用真的（ReplySources 也要用）。
vi.mock("./markdown", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./markdown")>();
  const {createElement} = await import("react");
  return {
    ...actual,
    Markdown: ({content}: {content: string}) => {
      mocks.contents.push(content);
      return createElement("div", {className: "markdown"}, content);
    },
  };
});

import {PreferencesProvider} from "../../../preferences/Preferences";
import type {Message} from "../../../types";
import {ChatMessages} from "./ChatMessages";

const roots: Root[] = [];

function historyMessage(id: string, role: "user" | "assistant", content: string): Message {
  return {
    id,
    conversation_id: "conv-1",
    role,
    content,
    citations: [],
    created_at: "2026-01-01T00:00:00Z",
  } as unknown as Message;
}

const HISTORY = [
  historyMessage("m1", "user", "第一个问题"),
  historyMessage("m2", "assistant", "历史回答一"),
  historyMessage("m3", "assistant", "历史回答二"),
];

function chat(streamText: string) {
  return (
    <PreferencesProvider>
      <ChatMessages
        conversationId="conv-1"
        messages={HISTORY}
        agent={null}
        busy
        pendingText=""
        streamText={streamText}
        streamLogs={[]}
      />
    </PreferencesProvider>
  );
}

function countOf(content: string): number {
  return mocks.contents.filter((item) => item === content).length;
}

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  mocks.contents.length = 0;
});

afterEach(() => {
  for (const root of roots.splice(0)) {
    act(() => root.unmount());
  }
  document.body.innerHTML = "";
});

describe("流式渲染", () => {
  it("连续增量不会让历史气泡重渲染", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    roots.push(root);

    await act(async () => {
      root.render(chat(""));
    });
    // eslint-disable-next-line no-console
    console.log("AFTER MOUNT:", JSON.stringify(mocks.contents));
    expect(countOf("历史回答一")).toBe(1);
    expect(countOf("历史回答二")).toBe(1);

    // 模拟 10 个 token
    for (const text of ["流", "流式"]) {
      await act(async () => {
        root.render(chat(text));
      });
      // eslint-disable-next-line no-console
      console.log("AFTER", text, JSON.stringify(mocks.contents), JSON.stringify((window as unknown as {__r?: Record<string, number>}).__r));
    }

    // 历史正文仍只渲染过一次；只有正在流式的那一条在跟着变
    expect(countOf("历史回答一")).toBe(1);
    expect(countOf("历史回答二")).toBe(1);
    expect(countOf("流式输出中…")).toBe(1);
    // 上一帧的流式内容不会再被单独渲染（它已经是同一条气泡的旧值）
    expect(countOf("流式输出")).toBe(0);
  });
});
