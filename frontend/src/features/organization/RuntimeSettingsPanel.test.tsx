import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  runtimeSettings: vi.fn(async () => ({
    enabled: true,
    items: [
      {
        key: "context_max_chars",
        label: "上下文预算（字符）",
        description: "单次请求可装入上下文的字符预算。",
        value_type: "int",
        minimum: 1000,
        maximum: 2000000,
        has_value: true,
        source: "tenant",
        updated_by: "key:test",
        updated_at: "2026-12-03T00:00:00Z",
        created_at: "2026-12-03T00:00:00Z",
      },
      {
        key: "model_timeout_seconds",
        label: "模型调用超时（秒）",
        description: "模型调用超时。",
        value_type: "float",
        minimum: 1,
        maximum: 600,
        has_value: false,
        source: "default",
        updated_by: null,
        updated_at: null,
        created_at: null,
      },
    ],
  })),
  runtimeSettingsEffective: vi.fn(async () => ({
    items: [
      {key: "context_max_chars", value: 64000, source: "tenant"},
      {key: "model_timeout_seconds", value: 60, source: "default"},
    ],
  })),
  saveRuntimeSetting: vi.fn(async () => ({})),
  clearRuntimeSetting: vi.fn(async () => undefined),
  degradations: vi.fn(async () => ({
    generated_at: "2026-12-05T00:00:00Z",
    summary: {total: 3, available: 1, degraded: 1, disabled: 1, unknown: 0},
    capabilities: [
      {
        id: "upload.multipart",
        area: "上传",
        label: "文件上传",
        status: "degraded",
        reason: "未安装 python-multipart：五个上传端点返回 501，其余接口正常",
        fix: "pip install python-multipart 后重启",
        location: "backend/app/api/uploads.py",
      },
      {
        id: "tools.browser",
        area: "工具",
        label: "浏览器自动化",
        status: "disabled",
        reason: "BROWSER_ENABLED=false（默认关闭，不是故障）",
        fix: "设置 BROWSER_ENABLED=true",
        location: "backend/app/services/browser/tools.py",
      },
      {
        id: "knowledge.ocr",
        area: "知识库",
        label: "扫描件 OCR",
        status: "available",
        reason: "引擎：local",
        fix: "安装 rapidocr",
        location: "backend/app/services/knowledge_base/ocr.py",
      },
    ],
  })),
  preferences: vi.fn(async () => ({preferences: {}})),
  savePreferences: vi.fn(async () => ({preferences: {}})),
}));

vi.mock("../../api", () => ({
  ApiError: class extends Error {
    status = 0;
  },
  api: {
    runtimeSettings: mocks.runtimeSettings,
    runtimeSettingsEffective: mocks.runtimeSettingsEffective,
    saveRuntimeSetting: mocks.saveRuntimeSetting,
    clearRuntimeSetting: mocks.clearRuntimeSetting,
    degradations: mocks.degradations,
    preferences: mocks.preferences,
    savePreferences: mocks.savePreferences,
  },
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {RuntimeSettingsPanel} from "./RuntimeSettingsPanel";

const roots: Root[] = [];

async function render(canManage: boolean): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <RuntimeSettingsPanel canManage={canManage} onError={() => undefined} />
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
  mocks.runtimeSettings.mockClear();
  mocks.runtimeSettingsEffective.mockClear();
});

afterEach(() => {
  for (const root of roots.splice(0)) {
    act(() => root.unmount());
  }
  document.body.innerHTML = "";
});

describe("运行时配置面板", () => {
  it("按接口数据渲染键、生效值与来源", async () => {
    const container = await render(true);
    const html = container.innerHTML;
    expect(html).toContain("上下文预算（字符）");
    expect(html).toContain("context_max_chars");
    expect(html).toContain("64000");
    expect(html).toContain("租户覆盖");
    expect(html).toContain("已覆盖");
    expect(html).toContain("模型调用超时（秒）");
    expect(html).toContain("默认值");
  });

  it("只读角色没有编辑动作", async () => {
    const container = await render(false);
    expect(container.innerHTML).toContain("当前角色只能查看");
    // 动作按钮保留在表里（便于理解能做什么），但只读角色下全部禁用。
    const actions = [...container.querySelectorAll("button")].filter(
      (item) => item.textContent === "编辑" || item.textContent === "清除",
    );
    expect(actions.length).toBeGreaterThan(0);
    expect(actions.every((item) => item.hasAttribute("disabled"))).toBe(true);
  });
});

describe("能力与降级", () => {
  it("按四态渲染能力、原因与恢复方式", async () => {
    const container = await render(true);
    const html = container.innerHTML;
    expect(html).toContain("能力与降级");
    expect(html).toContain("文件上传");
    expect(html).toContain("降级");
    expect(html).toContain("未安装 python-multipart");
    expect(html).toContain("pip install python-multipart 后重启");
    // 默认关闭不算故障
    expect(html).toContain("已关闭");
    expect(html).toContain("正常 1");
  });

  it("接口失败时不显示空表，给重试", async () => {
    mocks.degradations.mockImplementationOnce(async () => {
      throw new Error("boom");
    });
    const container = await render(true);
    let html = container.innerHTML;
    expect(html).toContain("降级状态加载失败");
    expect(html).not.toContain("文件上传");

    const retry = [...container.querySelectorAll("button")].find((item) =>
      (item.textContent ?? "").includes("重试"),
    );
    expect(retry).toBeTruthy();
    act(() => {
      retry?.dispatchEvent(new MouseEvent("click", {bubbles: true}));
    });
    await act(async () => {
      await Promise.resolve();
    });
    html = container.innerHTML;
    expect(html).not.toContain("降级状态加载失败");
    expect(html).toContain("文件上传");
  });
});
