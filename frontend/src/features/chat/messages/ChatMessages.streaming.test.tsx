/**
 * 流式增量不应该让历史消息重渲染。
 *
 * 这是 `memo` 契约的行为验证：把 `Markdown` 换成一个会计数的替身，然后模拟
 * 「每来一个 token 就重渲染一次消息列表」。如果气泡行的 `memo` 失效，每条历史
 * 消息的正文都会在每个 token 上重新渲染一次——真实代价是整段 Markdown 重新解析。
 *
 * 注意夹具：`PreferencesProvider` 必须只渲染一次。它的 context value 是内联对象
 * （`Preferences.tsx` 的 `value={{...}}`），provider 每重渲染一次就会刷新所有
 * 消费者，那样测出来的是夹具本身的开销，而不是这里的记忆化。
 */

import {act, useState} from "react";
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

/** 只让流式文本这一处状态变化，别把 provider 也带着重渲染。 */
let feed: (text: string) => void = () => undefined;

function Feed() {
  const [streamText, setStreamText] = useState("");
  feed = setStreamText;
  return (
    <ChatMessages
      conversationId="conv-1"
      messages={HISTORY}
      agent={null}
      busy
      pendingText=""
      streamText={streamText}
      streamLogs={[]}
    />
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
      root.render(
        <PreferencesProvider>
          <Feed />
        </PreferencesProvider>,
      );
    });
    expect(countOf("历史回答一")).toBe(1);
    expect(countOf("历史回答二")).toBe(1);

    for (const text of ["流", "流式", "流式输", "流式输出", "流式输出中", "流式输出中…"]) {
      await act(async () => {
        feed(text);
      });
    }

    // 历史正文一次都没重新渲染；跟着变的只有正在流式的那一条。
    expect(countOf("历史回答一")).toBe(1);
    expect(countOf("流式输出中…")).toBe(1);
    // 最后一条历史气泡因为「后面接上了同角色气泡」，圆角位置会变一次，这是允许的。
    expect(countOf("历史回答二")).toBeLessThanOrEqual(2);
  });
});
