import {act} from "react";
import {createRoot} from "react-dom/client";
import {beforeEach, expect, it, vi} from "vitest";
import {api} from "../../api";
import type {AdminOverview, Me} from "../../types";
import {PreferencesProvider} from "../../preferences/Preferences";
import {AdminPanel} from "./AdminPanel";

const overview: AdminOverview = {
  tenants: 0,
  active_tenants: 0,
  api_keys: 0,
  memberships: 0,
  tool_definitions: 0,
  runs: 0,
  artifacts: 0,
  audit_logs: 0,
};

const me: Me = {
  key_id: "admin-key",
  name: "Admin",
  role: "admin",
  permissions: ["read"],
  platform_admin: true,
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

it("代操作页把目标、原因、模式和时限分组展示", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.spyOn(api, "adminOverview").mockResolvedValue(overview);
  vi.spyOn(api, "adminTenants").mockResolvedValue([]);
  vi.spyOn(api, "impersonationGrants").mockResolvedValue([]);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <AdminPanel me={me} onError={vi.fn()} />
        </PreferencesProvider>,
      ),
    );
    const tab = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
      (element) => element.textContent === "代操作",
    );
    expect(tab).toBeDefined();
    await act(async () => tab?.click());
    expect(host.textContent).toContain("目标租户");
    expect(host.textContent).toContain("原因（至少 5 字）");
    expect(host.textContent).toContain("访问模式");
    expect(host.textContent).toContain("有效期（分钟）");
    expect(host.textContent).toContain("授权记录");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
