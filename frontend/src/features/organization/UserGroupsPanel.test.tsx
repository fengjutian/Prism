import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  userGroups: vi.fn(async () => [
    {
      id: "g1",
      name: "客服一组",
      description: "一线支持",
      created_by: "key:test",
      member_count: 2,
      created_at: "2026-12-06T00:00:00Z",
      updated_at: "2026-12-06T00:00:00Z",
    },
  ]),
  users: vi.fn(async () => [
    {
      id: "u1",
      tenant_id: "default",
      subject: "api_key:k1",
      display_name: "张三",
      auth_source: "api_key",
      created_at: "2026-12-06T00:00:00Z",
      updated_at: "2026-12-06T00:00:00Z",
    },
  ]),
  createUserGroup: vi.fn(async () => ({})),
  deleteUserGroup: vi.fn(async () => undefined),
  userGroup: vi.fn(async () => ({members: []})),
  replaceUserGroupMembers: vi.fn(async () => ({})),
}));

vi.mock("../../api", () => ({
  ApiError: class extends Error {
    status = 0;
  },
  api: {
    userGroups: mocks.userGroups,
    users: mocks.users,
    createUserGroup: mocks.createUserGroup,
    deleteUserGroup: mocks.deleteUserGroup,
    userGroup: mocks.userGroup,
    replaceUserGroupMembers: mocks.replaceUserGroupMembers,
  },
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {UserGroupsPanel} from "./UserGroupsPanel";

const roots: Root[] = [];

async function render(canManage: boolean): Promise<string> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <UserGroupsPanel canManage={canManage} onError={() => undefined} />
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
  mocks.userGroups.mockClear();
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("用户组面板", () => {
  it("列出组名、说明与成员数", async () => {
    const html = await render(true);
    expect(html).toContain("客服一组");
    expect(html).toContain("一线支持");
    expect(html).toContain("管理成员");
    expect(html).toContain("新建用户组");
  });

  it("无管理权限时不显示创建入口，但有只读提示", async () => {
    const html = await render(false);
    expect(html).toContain("客服一组");
    expect(html).toContain("查看成员");
    expect(html).not.toContain("新建用户组");
    expect(html).toContain("只能查看用户组");
  });
});
