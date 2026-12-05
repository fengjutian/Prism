import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  conversationVersions: vi.fn(async () => ({
    items: [
      {
        id: "v2",
        conversation_id: "c1",
        version: 2,
        message_count: 4,
        source: "auto",
        label: null,
        run_id: null,
        created_by: "system",
        created_at: "2026-12-03T06:00:00Z",
      },
      {
        id: "v1",
        conversation_id: "c1",
        version: 1,
        message_count: 2,
        source: "manual",
        label: "里程碑",
        run_id: null,
        created_by: "key:test",
        created_at: "2026-12-03T05:00:00Z",
      },
    ],
  })),
  createConversationVersion: vi.fn(async () => ({})),
  restoreConversationVersion: vi.fn(async () => ({conversation: {id: "c2"}, message_count: 2, version: 1})),
}));

vi.mock("../../../api", () => ({
  ApiError: class extends Error {
    status = 0;
  },
  api: {
    conversationVersions: mocks.conversationVersions,
    createConversationVersion: mocks.createConversationVersion,
    restoreConversationVersion: mocks.restoreConversationVersion,
  },
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../../preferences/Preferences";
import {ConversationHistory} from "./ConversationHistory";

const roots: Root[] = [];

async function render(): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <ConversationHistory
          conversationId="c1"
          open
          onOpenChange={() => undefined}
          onRestored={() => undefined}
          onError={() => undefined}
        />
      </PreferencesProvider>,
    );
  });
  return container;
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
  mocks.conversationVersions.mockClear();
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("会话历史抽屉", () => {
  it("列出服务端返回的版本与来源", async () => {
    await render();
    // Drawer 走 portal，挂在 document.body 上。
    const html = document.body.innerHTML;
    expect(html).toContain("会话历史");
    expect(html).toContain("v2");
    expect(html).toContain("v1");
    expect(html).toContain("自动");
    expect(html).toContain("手动");
    expect(html).toContain("里程碑");
  });
});
