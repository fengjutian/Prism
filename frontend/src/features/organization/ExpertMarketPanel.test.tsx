import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  expertPackages: vi.fn(async () => [
    {
      id: "p1",
      name: "ops-pack",
      description: "运维专家包",
      author: "tester",
      latest_version: "1.0.0",
      signed: true,
      installed_version: null,
      updated_at: "2026-12-03T00:00:00Z",
    },
    {
      id: "p2",
      name: "installed-pack",
      description: "已装",
      author: null,
      latest_version: "2.0.0",
      signed: false,
      installed_version: "1.0.0",
      updated_at: "2026-12-03T00:00:00Z",
    },
  ]),
  installExpertPackage: vi.fn(async () => ({
    package: "ops-pack",
    version: "1.0.0",
    agents: 1,
    skills: 1,
    installation_id: "i1",
  })),
  uninstallExpertPackage: vi.fn(async () => ({package: "installed-pack", deleted: [], skipped: []})),
  upgradeExpertPackage: vi.fn(async () => ({
    package: "installed-pack",
    version: "2.0.0",
    agents: 1,
    skills: 1,
    installation_id: "i2",
  })),
}));

vi.mock("../../api", () => ({
  ApiError: class extends Error {
    status = 0;
  },
  api: {
    expertPackages: mocks.expertPackages,
    installExpertPackage: mocks.installExpertPackage,
    uninstallExpertPackage: mocks.uninstallExpertPackage,
    upgradeExpertPackage: mocks.upgradeExpertPackage,
  },
  publishExpertPackage: vi.fn(),
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {ExpertMarketPanel} from "./ExpertMarketPanel";

const roots: Root[] = [];

async function render(canPublish: boolean): Promise<string> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <ExpertMarketPanel canPublish={canPublish} onError={() => undefined} onInstalled={() => undefined} />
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
  mocks.expertPackages.mockClear();
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("专家市场面板", () => {
  it("列出包、最新版本与安装状态", async () => {
    const html = await render(true);
    expect(html).toContain("ops-pack");
    expect(html).toContain("1.0.0");
    expect(html).toContain("已签名");
    expect(html).toContain("安装");
    expect(html).toContain("发布专家包");
  });

  it("没有发布权限时不显示发布按钮", async () => {
    const html = await render(false);
    expect(html).not.toContain("发布专家包");
    expect(html).not.toContain("升级");
  });

  it("升级已安装的包至列表显示的目标版本", async () => {
    await render(true);
    const button = Array.from(document.querySelectorAll("button")).find(
      (item) => item.textContent?.trim() === "升级",
    );
    expect(button).toBeDefined();
    await act(async () => button?.click());
    expect(mocks.upgradeExpertPackage).toHaveBeenCalledWith("installed-pack", "2.0.0");
    expect(document.body.textContent).toContain("已升级 installed-pack 至 v2.0.0");
  });
});
