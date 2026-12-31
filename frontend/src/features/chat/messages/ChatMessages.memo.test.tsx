/**
 * 流式渲染的记忆化契约。
 *
 * 背景：`stores/chat/index.ts` 每收到一个 SSE 增量就 `setState` 一次，于是 `ChatMessages`
 * 在一次回复里会重渲染上千次。如果历史气泡跟着重渲染，每条消息都要重新解析一遍
 * Markdown——O(消息数 × token 数) 的纯 CPU 开销，长会话直接卡死。
 *
 * 这层优化靠两个 `memo` 兜住：气泡行（`BubbleRow`）与正文（`Markdown`）。
 * 它们都不是能直接断言输出的纯函数，所以这里锁住「记忆化本身」：
 * 谁把 `memo(...)` 改成普通组件，测试立刻失败，而不是等用户觉得卡了才发现。
 */

import {describe, expect, it} from "vitest";
import {BubbleRow} from "./ChatMessages";
import {Markdown} from "./markdown";

const MEMO = Symbol.for("react.memo");

function isMemo(component: unknown): boolean {
  return (
    typeof component === "object" &&
    component !== null &&
    (component as {$$typeof?: symbol}).$$typeof === MEMO
  );
}

describe("流式渲染的记忆化", () => {
  it("Markdown 是 memo 组件：内容不变就不重新解析", () => {
    expect(isMemo(Markdown)).toBe(true);
  });

  it("BubbleRow 是 memo 组件：历史气泡不跟着每个 token 重渲染", () => {
    expect(isMemo(BubbleRow)).toBe(true);
  });
});
