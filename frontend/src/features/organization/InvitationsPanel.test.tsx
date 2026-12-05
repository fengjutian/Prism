import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  invitations: vi.fn(async () => ({
    items: [
      {
        id: "i1",
        email: "bob@example.com",
        provider: "oidc",
        role: "developer",
        invited_by: "key:test",
        expires_at: "2026-12-10T00:00:00Z",
        accepted_at: null,
        created_at: "2026-12-03T00:00:00Z",
        status: "pending",
      },
    ],
    total: 1,
    limit: 50,
    offset: 0,
  })),
  createInvitation: vi.fn(async () => ({})),
  revokeInvitation: vi.fn(async () => undefined),
}));

vi.mock("../../api", () => ({
  ApiError: class extends Error {
    status = 0;
  },
  api: {
    invitations: mocks.invitations,
    createInvitation: mocks.createInvitation,
    revokeInvitation: mocks.revokeInvitation,
  },
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {InvitationsPanel} from "./InvitationsPanel";

const roots: Root[] = [];

async function render(): Promise<string> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <InvitationsPanel onError={() => undefined} />
      </PreferencesProvider>,
    );
  });
  return document.body.innerHTML;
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
  mocks.invitations.mockClear();
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("邀请面板", () => {
  it("列出邀请的邮箱、角色与状态", async () => {
    const html = await render();
    expect(html).toContain("bob@example.com");
    expect(html).toContain("developer");
    expect(html).toContain("待接受");
    expect(html).toContain("创建邀请");
  });
});
