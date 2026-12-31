import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  tools: vi.fn(async () => ({items: [], total: 0})),
  auditLogs: vi.fn(async () => ({items: [], total: 0})),
  auditActions: vi.fn(async () => [] as string[]),
  networkEgressEvents: vi.fn(async () => ({items: [], total: 0})),
  subscribeNetworkEvents: vi.fn(() => () => undefined),
  pluginApps: vi.fn(async () => [{plugin: "demo", id: "dashboard", name: "Demo", labels: {zh: "示例面板"}}]),
  plugins: vi.fn(async () => [
    {
      name: "weather_card",
      description: "天气卡片",
      version: "1.2.0",
      kind: "tool",
      icon: "🌤️",
      group: "lifestyle",
      input_schema: {type: "object"},
      permissions: ["read:text"],
      timeout_seconds: 10,
      read_only: true,
      requires_approval: false,
      config_fields: [
        {
          name: "unit",
          type: "select",
          label: "温度单位",
          required: false,
          default: "celsius",
          options: ["celsius", "fahrenheit"],
          max_length: 2000,
        },
      ],
      skills: [],
      installed: false,
      ui: {entry: "ui/dist/index.js"},
    },
    {
      name: "writing_coach",
      description: "写作教练",
      version: "1.0.0",
      kind: "skill",
      icon: "✍️",
      group: "lifestyle",
      input_schema: {type: "object"},
      permissions: [],
      timeout_seconds: 10,
      read_only: false,
      requires_approval: false,
      config_fields: [],
      skills: ["writing-coach"],
      installed: false,
      ui: {},
    },
    {
      name: "prompt_guard",
      description: "危险命令守卫",
      version: "1.0.0",
      kind: "hook",
      icon: "🛡️",
      group: "ops",
      input_schema: {type: "object"},
      permissions: [],
      timeout_seconds: 3,
      read_only: false,
      requires_approval: false,
      config_fields: [],
      skills: [],
      installed: false,
      ui: {},
    },
  ]),
  pluginHooks: vi.fn(async () => ({
    bindings: [],
    available: ["prompt_guard"],
  })),
  mcpServers: vi.fn(async () => ({servers: [], source: "none"}) as never),
  mcpMarket: vi.fn(async () => ({entries: []})),
  agentTools: vi.fn(async () => ({items: [], total: 0})),
  marketPlugins: vi.fn(async () => [
    {
      id: "weather_card",
      name: "weather_card",
      title: "天气卡片",
      description: "天气卡片",
      summary: "自带界面的插件示例",
      version: "1.3.0",
      kind: "tool",
      group: "lifestyle",
      author: "平台内置",
      category: "lifestyle",
      tags: ["weather"],
      icon: "🌤️",
      permissions: [],
      read_only: true,
      renderer: "",
      ui_entry: "ui/dist/index.js",
      input_schema: {
        type: "object",
        properties: {city: {type: "string", description: "城市名"}},
        required: ["city"],
      },
      requires_approval: false,
      hooks: [],
      config_fields: [],
      skills: [],
      installed: true,
      installed_version: "1.2.0",
      upgrade_available: true,
    },
  ]),
  registerPlugin: vi.fn(),
  importPluginSkills: vi.fn(async () => ({plugin: "writing_coach", imported: ["writing-coach"]})),
  upgradeMarketPlugin: vi.fn(async () => ({})),
  bindPluginHook: vi.fn(async () => ({})),
  unbindPluginHook: vi.fn(async () => undefined),
  pluginConfig: vi.fn(async () => ({tool_name: "weather_card", agent_id: "a1", fields: [], config: {}})),
  savePluginConfig: vi.fn(),
  resetPluginConfig: vi.fn(),
  installMarketPlugin: vi.fn(),
  uninstallMarketPlugin: vi.fn(),
  uploadMarketPackage: vi.fn(),
  installMcpServer: vi.fn(),
  uninstallMcpServer: vi.fn(),
  uploadMcpPackage: vi.fn(),
  createPolicyRule: vi.fn(),
  changeToolAccess: vi.fn(),
  createTool: vi.fn(),
  updateTool: vi.fn(),
  verifyAudit: vi.fn(),
}));

vi.mock("../../api", () => ({
  api: mocks,
  tokenStore: {get: () => "", set: () => undefined},
  readCsrfToken: () => "",
}));

vi.mock("../../client/networkEventsStream", () => ({
  subscribeNetworkEvents: mocks.subscribeNetworkEvents,
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {ToolsPanel} from "./ToolsPanel";

const roots: Root[] = [];

const AGENTS = [
  {id: "a1", name: "测试 Agent"},
  {id: "a2", name: "网站复刻专家"},
] as never;
const ME = {role: "admin", permissions: ["write:tools", "write:policy"], platform_admin: true} as never;

async function render(): Promise<void> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <ToolsPanel agents={AGENTS} me={ME} onError={() => undefined} />
      </PreferencesProvider>,
    );
  });
}

function clickByText(text: string) {
  const button = [...document.querySelectorAll("button")].find((item) =>
    (item.textContent ?? "").includes(text),
  );
  expect(button, `找不到按钮：${text}`).toBeTruthy();
  act(() => {
    button?.dispatchEvent(new MouseEvent("click", {bubbles: true}));
  });
}

async function openTab(key: string) {
  await act(async () => {
    document.querySelector<HTMLButtonElement>(`#tab-${key}`)?.click();
  });
}

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  for (const mock of Object.values(mocks)) mock.mockClear();
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("工具授权", () => {
  it("默认打开工具中心，分类内只预选可用的只读工具", async () => {
    const rows = ["video.info", "image.info", "image.crop", "word.read", "image.unknown"].map((name) => ({
      name,
      description: "demo",
      execution_type: "builtin",
      enabled: true,
      allowed: false,
      reason: "policy",
      read_only: name === "image.unknown" ? undefined : name !== "image.crop",
      missing_dependencies: name === "video.info" ? ["ffprobe"] : [],
      requires_approval: name === "image.crop",
    }));
    mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total: rows.length});
    await render();
    expect(document.querySelector("#tab-policy")?.textContent).toContain("工具中心");
    clickByText("图片与音视频");
    const main = document.querySelector(".tool-center-main");
    expect(main?.textContent).not.toContain("word.read");
    expect(main?.textContent).toContain("ffprobe");
    expect(main?.textContent).toContain("需审批");
    clickByText("预选只读项");
    expect(document.querySelector(".tool-center-preview")?.textContent).toBe("将允许：image.info");
    expect(mocks.changeToolAccess).not.toHaveBeenCalled();
    clickByText("文档与表格");
    expect(document.querySelector(".tool-center-preview")).toBeNull();
    expect(main?.textContent).toContain("word.read");
  });
  it.each([
    ["Python 开发", "shell.python.test"],
    ["Rust 开发", "shell.rust.test"],
    ["Go 开发", "shell.go.test"],
    ["PDF 文档", "pdf.info"],
    ["Word 文档", "word.info"],
    ["Excel 表格", "excel.sheets"],
    ["PPT 演示", "ppt.info"],
    ["图片处理", "image.info"],
    ["TAR 与 GZIP", "tar.extract"],
    ["文件核对", "file.compare"],
    ["文件批量整理", "file.inventory"],
    ["文件备份与比对", "file.snapshot"],
    ["浏览器页面检查", "browser.tabs"],
    ["网站设计审查", "browser.web_colors"],
    ["已绑定窗口操作", "desktop.window_info"],
    ["桌面布局分析", "desktop.changed_region"],
    ["构建日志与环境", "shell.log_tail"],
    ["源码静态分析", "code.imports"],
    ["Git历史分析", "git.current"],
    ["SQLite数据分析", "database.views"],
    ["API契约检查", "api.summary"],
    ["本地 API 测试", "api.mock_start"],
    ["网站分析与质量检测", "site.snapshot"],
    ["工作流分析", "workflow.validate"],
    ["PDF表单与标注", "pdf.bookmarks"],
    ["Word排版与套打", "word.toc"],
    ["Excel分析与整理", "excel.pivot"],
    ["PPT布局与图表", "ppt.masters"],
    ["Visio基础绘图", "visio.create"],
    ["结构图与甘特图", "diagram.uml"],
    ["电子书与网页转换", "convert.markdown_html"],
    ["OCR结构化识别", "ocr.layout"],
    ["图片修整与排版", "image.remove_background"],
    ["PDF专业处理", "pdf.render"],
    ["Word高级编辑", "word.template"],
    ["Excel高级处理", "excel.freeze"],
    ["PPT高级编辑", "ppt.set_notes"],
    ["文档格式转换", "convert.office_pdf"],
    ["图片专业处理", "image.watermark"],
    ["视频高级处理", "video.concat"],
    ["音频编辑", "audio.info"],
    ["流程图与绘图", "diagram.flow"],
    ["邮件文件", "mail.read"],
    ["日历文件", "calendar.read"],
    ["表格数据处理", "data.merge"],
    ["7z 归档", "archive7z.extract"],
    ["RAR 读取", "rar.extract"],
    ["加密 ZIP", "zip_aes.extract"],
    ["ZIP 压缩包", "zip.extract"],
    ["视频处理", "video.info"],
    ["Java 开发", "shell.maven.test"],
    ["SQLite 只读", "database.query"],
    ["Git 只读", "git.branches"],
  ])("%s 仅预选本组开发工具", async (group, tool) => {
    const accessKits: Record<string, string> = {
      "file.compare": "fileChecks",
      "browser.tabs": "pageAudit",
      "browser.web_colors": "designAudit",
      "desktop.window_info": "nativeWindow",
      "desktop.changed_region": "uiReview",
      "shell.log_tail": "buildReports",
      "code.imports": "sourceReview",
      "git.current": "gitReview",
      "database.views": "sqliteReview",
      "api.mock_start": "apiLab",
      "api.summary": "contractReview",
      "data.merge": "tables",
      "pdf.info": "pdf",
      "word.info": "word",
      "word.read": "word",
      "excel.sheets": "excel",
      "ppt.info": "ppt",
      "image.info": "image",
      "image.crop": "image",
      "archive7z.extract": "archive7z",
      "rar.extract": "rar",
      "zip_aes.extract": "zip_aes",
      "tar.extract": "tar",
      "zip.extract": "zip",
      "video.info": "video",
      "shell.python.test": "python",
      "shell.go.test": "go",
      "shell.maven.test": "java",
      "shell.rust.test": "rust",
      "git.branches": "git",
      "database.query": "sqlite",
      "site.snapshot": "websiteReview",
      "workflow.validate": "workflowReview",
      "file.snapshot": "filePro",
      "pdf.bookmarks": "pdfPro",
      "word.toc": "wordPro",
      "excel.pivot": "excelPro",
      "ppt.masters": "pptPro",
      "visio.create": "visioPro",
      "diagram.uml": "diagramPro",
      "convert.markdown_html": "convertPro",
      "ocr.layout": "ocrPro",
      "image.remove_background": "imagePro",
      "file.inventory": "filePlus",
      "pdf.render": "pdfPlus",
      "word.template": "wordPlus",
      "excel.freeze": "excelPlus",
      "ppt.set_notes": "pptPlus",
      "convert.office_pdf": "convertPlus",
      "image.watermark": "imagePlus",
      "video.concat": "videoPlus",
      "audio.info": "audioPlus",
      "diagram.flow": "diagramPlus",
      "mail.read": "mailPlus",
      "calendar.read": "calendarPlus",
    };
    const rows = [
      "shell.python.test",
      "shell.rust.test",
      "shell.go.test",
      "pdf.info",
      "word.info",
      "excel.sheets",
      "ppt.info",
      "image.info",
      "tar.extract",
      "file.compare",
      "file.inventory",
      "file.snapshot",
      "browser.tabs",
      "browser.web_colors",
      "desktop.window_info",
      "desktop.changed_region",
      "shell.log_tail",
      "code.imports",
      "git.current",
      "database.views",
      "api.summary",
      "api.mock_start",
      "site.snapshot",
      "workflow.validate",
      "pdf.bookmarks",
      "word.toc",
      "excel.pivot",
      "ppt.masters",
      "visio.create",
      "diagram.uml",
      "convert.markdown_html",
      "ocr.layout",
      "image.remove_background",
      "pdf.render",
      "word.template",
      "excel.freeze",
      "ppt.set_notes",
      "convert.office_pdf",
      "image.watermark",
      "video.concat",
      "audio.info",
      "diagram.flow",
      "mail.read",
      "calendar.read",
      "data.merge",
      "archive7z.extract",
      "rar.extract",
      "zip_aes.extract",
      "zip.extract",
      "video.info",
      "shell.maven.test",
      "database.query",
      "git.branches",
      "git.commit",
      "shell.exec",
    ].map((name) => ({
      name,
      access_kit: accessKits[name] ?? null,
      description: "test",
      execution_type: "builtin",
      reason: "policy",
      enabled: true,
      policy_blocked: false,
      allowed: false,
    }));
    mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total: rows.length});
    await render();
    await act(async () => document.querySelector<HTMLButtonElement>("#tab-policy")?.click());
    clickByText(group);
    clickByText("仅选择待授权项");
    const panel = document.querySelector(".access-panel")?.textContent;
    expect(panel).toContain(`将允许：${tool}`);
    for (const {name} of rows) if (name !== tool) expect(panel).not.toContain(name);
    expect(mocks.changeToolAccess).not.toHaveBeenCalled();
  });

  it("工具包只预选符合条件的内置工具，确认前不更改策略", async () => {
    const rows = [
      "shell.exec",
      "shell.test",
      "shell.lint",
      "shell.typecheck",
      "shell.scripts",
      "shell.environment",
      "shell.build",
    ].map((name) => ({
      name,
      description: "test",
      execution_type: name === "shell.environment" ? "plugin" : "builtin",
      access_kits:
        name === "shell.exec"
          ? null
          : name === "shell.build"
            ? {development: 21}
            : name === "shell.scripts"
              ? {development: 21, checks: 14}
              : {checks: 14},
      reason: "policy",
      enabled: name !== "shell.lint",
      policy_blocked: name === "shell.typecheck",
      allowed: name === "shell.scripts",
    }));
    mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total: rows.length});
    await render();
    await act(async () => document.querySelector<HTMLButtonElement>("#tab-policy")?.click());
    clickByText("项目验证");
    const panel = document.querySelector(".access-panel");
    expect(panel?.textContent).toContain("待授权 1 项，已放行 1 项，受限或停用 2 项");
    expect(panel?.textContent).not.toContain("shell.exec");
    expect(panel?.textContent).not.toContain("shell.environment");
    expect(panel?.textContent).toContain("未注册 10 项");
    clickByText("本机开发");
    expect(panel?.textContent).toContain("shell.scripts");
    expect(panel?.textContent).toContain("未注册 19 项");
    clickByText("项目验证");
    clickByText("仅选择待授权项");
    expect(panel?.textContent).toContain("将允许：shell.test");
    expect(mocks.changeToolAccess).not.toHaveBeenCalled();
    mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total: rows.length});
    await act(async () => clickByText("批量允许"));
    expect(mocks.changeToolAccess).toHaveBeenCalledWith("a1", ["shell.test"], "allow");
    clickByText("清除筛选");
    expect(panel?.textContent).toContain("shell.exec");
  });
  it("搜索后仅在选定目标时切换智能体", async () => {
    await render();
    await act(async () => document.querySelector<HTMLButtonElement>("#tab-policy")?.click());
    const input = document.querySelector<HTMLInputElement>("#agent-select");
    expect(input).toBeTruthy();
    await act(async () => {
      input?.focus();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "复刻");
      input?.dispatchEvent(new Event("input", {bubbles: true}));
    });
    expect(mocks.agentTools).toHaveBeenLastCalledWith("a1");
    expect(input?.value).toBe("复刻");
    await act(async () =>
      input?.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowDown", bubbles: true})),
    );
    const choice = Array.from(
      document.querySelectorAll<HTMLElement>(".ui-autocomplete-popup .ui-select-option"),
    ).find((el) => el.textContent === "网站复刻专家");
    expect(choice, input?.outerHTML).toBeTruthy();
    await act(async () => choice?.click());
    expect(mocks.agentTools).toHaveBeenLastCalledWith("a2");
  });
  it.each([
    [500, "allow"],
    [501, "deny"],
    [558, "allow"],
    // 558 行授权变更要走真实的分批提交 + 二次重试，渲染和断言都超过 vitest
    // 默认的 5 秒；这条用例慢是预期的，不该按 flaky 处理，放宽超时即可。
  ] as const)(
    "分批提交 %i 项授权变更 %s",
    async (total, effect) => {
      const rows = Array.from({length: total}, (_, i) => ({
        name: `misc.${i}`,
        description: "test",
        execution_type: "builtin",
        reason: "policy",
        enabled: true,
        policy_blocked: false,
        allowed: effect === "deny",
      }));
      mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total});
      await render();
      await act(async () => document.querySelector<HTMLButtonElement>("#tab-policy")?.click());
      clickByText(`选择可修改的 ${total} 项`);
      const submit = () => clickByText(effect === "allow" ? "批量允许" : "批量拒绝");
      if (total === 558) {
        mocks.changeToolAccess.mockResolvedValueOnce([]).mockRejectedValueOnce(new Error("offline"));
        mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total});
      }
      await act(async () => submit());
      const calls = mocks.changeToolAccess.mock.calls;
      expect(calls.map(([, names]) => names.length)).toEqual(total === 500 ? [500] : [500, total - 500]);
      expect(new Set(calls.flatMap(([, names]) => names))).toEqual(new Set(rows.map((row) => row.name)));
      expect(calls.every(([id, , action]) => id === "a1" && action === effect)).toBe(true);
      if (total === 558) {
        expect(document.querySelector(".access-panel")?.textContent).toContain("已选 58 项");
        await act(async () => submit());
        expect(calls[2]).toEqual(calls[1]);
      }
    },
    30_000,
  );
  it("可搜索所有工具，批量操作跳过停用、受限和无需变更的项目", async () => {
    const rows = Array.from({length: 13}, (_, i) => ({
      name: i < 9 ? `misc.${i}` : `browser.${i}`,
      description: "test",
      execution_type: "builtin",
      reason: "policy",
      enabled: i !== 10,
      policy_blocked: i === 11,
      allowed: i === 12,
    }));
    mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total: rows.length});
    await render();
    await act(async () => document.querySelector<HTMLButtonElement>("#tab-policy")?.click());
    const input = document.querySelector<HTMLInputElement>('input[aria-label="搜索工具"]');
    expect(input).toBeTruthy();
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "browser");
      input?.dispatchEvent(new Event("input", {bubbles: true}));
    });
    const panel = document.querySelector(".access-panel");
    expect(panel?.textContent).not.toContain("misc.0");
    expect(panel?.textContent).toContain("browser.12");
    clickByText("选择可修改的 2 项");
    mocks.agentTools.mockResolvedValueOnce({items: rows as never[], total: rows.length});
    await act(async () => clickByText("批量允许"));
    expect(mocks.changeToolAccess).toHaveBeenCalledWith("a1", ["browser.9"], "allow");
    expect(panel?.textContent).toContain("未生效");
  });
});

describe("插件分区", () => {
  it("显示版本徽标、kind 标签与自带界面标记", async () => {
    await render();
    await openTab("plugins");
    const html = document.body.innerHTML;
    expect(html).toContain("v1.2.0");
    expect(html).toContain("v1.0.0");
    expect(html).toContain("技能");
    expect(html).toContain("钩子");
    expect(html).toContain("自带界面");
  });

  it("进入页面就拉市场，不必先点搜索", async () => {
    await render();
    await openTab("plugins");
    await openTab("market");
    await act(async () => {
      await Promise.resolve();
    });
    expect(mocks.marketPlugins).toHaveBeenCalled();
    expect(document.body.innerHTML).toContain("已装 v1.2.0");
  });

  it("按 kind 给出不同动作", async () => {
    await render();
    await openTab("plugins");
    const html = document.body.innerHTML;
    expect(html).toContain("导入技能");
    expect(html).toContain("配置");
    // tool 插件是「装上」，hook 插件是开关（开关没有文字按钮）
    expect(html).toContain("装上");
  });

  it("市场里标出新版本并给出升级按钮", async () => {
    await render();
    await openTab("plugins");
    await openTab("market");
    clickByText("刷新");
    await act(async () => {
      await Promise.resolve();
    });
    const html = document.body.innerHTML;
    expect(mocks.marketPlugins).toHaveBeenCalled();
    expect(html).toContain("已装 v1.2.0");
    expect(html).toContain("有新版本");
    expect(html).toContain("升级");
  });

  it("切换标签后保留市场筛选，且不重新请求市场", async () => {
    await render();
    await openTab("plugins");
    const tab = document.getElementById("tab-market") as HTMLButtonElement;
    const catalog = document.getElementById("tab-catalog") as HTMLButtonElement;
    act(() => tab.click());
    const panel = document.getElementById("panel-market")!;
    const search = panel.querySelector("input")!;
    const loads = mocks.marketPlugins.mock.calls.length;

    act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(search, "no-match");
      search.dispatchEvent(new Event("input", {bubbles: true}));
    });
    expect(panel.textContent).toContain("没有匹配的插件");

    act(() => catalog.click());
    act(() => tab.click());
    expect(panel.querySelector("input")?.value).toBe("no-match");
    expect(panel.textContent).toContain("没有匹配的插件");
    expect(mocks.marketPlugins).toHaveBeenCalledTimes(loads);
  });

  it("详情抽屉展示功能与输入参数", async () => {
    await render();
    await openTab("plugins");
    await openTab("market");
    await act(async () => {
      await Promise.resolve();
    });
    clickByText("详情");
    await act(async () => {
      await Promise.resolve();
    });
    const html = document.body.innerHTML;
    expect(html).toContain("输入参数");
    expect(html).toContain("city");
    expect(html).toContain("城市名");
  });

  it("升级会调用升级接口", async () => {
    await render();
    await openTab("plugins");
    await openTab("market");
    clickByText("刷新");
    await act(async () => {
      await Promise.resolve();
    });
    const loadsBeforeUpgrade = [mocks.marketPlugins, mocks.plugins, mocks.tools].map(
      (load) => load.mock.calls.length,
    );
    clickByText("升级");
    await act(async () => {
      await Promise.resolve();
    });
    expect(mocks.upgradeMarketPlugin).toHaveBeenCalledWith("weather_card");
    [mocks.marketPlugins, mocks.plugins, mocks.tools].forEach((load, index) => {
      expect(load.mock.calls).toHaveLength(loadsBeforeUpgrade[index] + 1);
    });
  });
});

describe("工具注册", () => {
  it("保留切换标签前的草稿，提交后刷新工具列表", async () => {
    await render();
    const tab = (key: string) => document.querySelector<HTMLButtonElement>(`#tab-${key}`);
    await act(async () => tab("register")?.click());
    const panel = document.querySelector("#panel-register");
    const name = panel?.querySelector<HTMLInputElement>('input[aria-label="工具名"]');
    expect(name).toBeTruthy();
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(name, "  echo  ");
      name?.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await act(async () => tab("registered")?.click());
    await act(async () => tab("register")?.click());
    expect(name?.value).toBe("  echo  ");
    const loadsBefore = mocks.tools.mock.calls.length;
    const register = [...(panel?.querySelectorAll("button") ?? [])].find(
      (button) => button.textContent?.trim() === "注册工具",
    );
    expect(register).toBeTruthy();
    await act(async () => register?.click());
    expect(mocks.createTool).toHaveBeenCalledWith(
      expect.objectContaining({name: "echo", execution_type: "builtin"}),
    );
    expect(mocks.tools.mock.calls).toHaveLength(loadsBefore + 1);
    expect(name?.value).toBe("");
  });
});

describe("工具审计", () => {
  it("在独立网络事件页列出拒绝目标", async () => {
    mocks.networkEgressEvents.mockResolvedValueOnce({
      items: [
        {
          id: "event-1",
          audit_log_id: "audit-network",
          run_id: "run-network",
          invocation_id: "invocation-1",
          agent_id: "a1",
          tool_name: "run_shell",
          job_id: "job-network",
          event_time: "2026-01-01T00:00:00Z",
          protocol: "socks5",
          method: "CONNECT",
          host: "blocked.example",
          port: 443,
          reason: "not-allowlisted",
          created_at: "2026-01-01T00:00:00Z",
        },
      ] as never[],
      total: 2,
    });
    mocks.networkEgressEvents.mockResolvedValueOnce({
      items: [
        {
          id: "event-2",
          audit_log_id: "audit-network-2",
          run_id: "run-network",
          invocation_id: "invocation-2",
          agent_id: "a1",
          tool_name: "run_shell",
          job_id: "job-network",
          event_time: "2026-01-01T00:00:01Z",
          protocol: "http",
          method: "GET",
          host: "loaded.example",
          port: 80,
          reason: "not-allowlisted",
          created_at: "2026-01-01T00:00:01Z",
        },
      ] as never[],
      total: 2,
    });
    await render();
    await act(async () => {
      document.querySelector<HTMLButtonElement>("#tab-policy")?.click();
      document.querySelector<HTMLButtonElement>("#tab-network")?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(document.body.textContent).toContain("blocked.example:443");
    expect(document.body.textContent).toContain("socks5");
    expect(mocks.networkEgressEvents).toHaveBeenLastCalledWith(
      expect.objectContaining({limit: 50, host: undefined, tool_name: undefined, run_id: undefined}),
    );
    expect(mocks.subscribeNetworkEvents).toHaveBeenCalled();
    clickByText("加载更多");
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(document.body.textContent).toContain("loaded.example:80");
    expect(mocks.networkEgressEvents).toHaveBeenLastCalledWith(
      expect.objectContaining({
        limit: 50,
        offset: 1,
        host: undefined,
        tool_name: undefined,
        run_id: undefined,
      }),
    );
  });

  it("打开网络拒绝事件的审计详情", async () => {
    mocks.auditLogs.mockResolvedValueOnce({
      items: [
        {
          id: "audit-1",
          run_id: "run-1",
          request_id: null,
          actor: "agent:a1",
          action: "network.egress.denied",
          resource: "tool:run_shell",
          decision: "deny",
          reason: "出口代理拒绝网络目标",
          detail: {
            count: 1,
            violations: [
              {
                time: "2026-01-01T00:00:00Z",
                protocol: "http",
                method: "GET",
                user: "job-1",
                host: "denied.example",
                port: 443,
                reason: "not-allowlisted",
              },
            ],
          },
          created_at: "2026-01-01T00:00:00Z",
        },
      ] as never[],
      total: 1,
    });
    await render();
    await act(async () => {
      document.querySelector<HTMLButtonElement>("#tab-policy")?.click();
      document.querySelector<HTMLButtonElement>("#tab-audit")?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    clickByText("详情");
    expect(document.body.textContent).toContain("denied.example");
    expect(document.body.textContent).toContain("网络拒绝事件");
  });

  it("进入审计子页才加载审计，并把资源前缀交给服务端", async () => {
    await render();
    expect(mocks.auditLogs).not.toHaveBeenCalled();
    expect(mocks.auditActions).not.toHaveBeenCalled();
    // 审计在「策略与审计」下面的「审计日志」子页里：只打开外层的策略页
    // 还不会加载，必须再打开审计子页。
    await act(async () => document.querySelector<HTMLButtonElement>("#tab-policy")?.click());
    expect(mocks.auditActions).not.toHaveBeenCalled();
    await act(async () => document.querySelector<HTMLButtonElement>("#tab-audit")?.click());
    expect(mocks.auditActions).toHaveBeenCalledTimes(1);
    expect(mocks.auditLogs).toHaveBeenLastCalledWith({limit: 50, action: undefined, resource: undefined});
    const input = document.querySelector<HTMLInputElement>('input[placeholder*="tool:echo"]');
    expect(input).toBeTruthy();
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "  tool:echo  ");
      input?.dispatchEvent(new Event("input", {bubbles: true}));
    });
    expect(mocks.auditLogs).toHaveBeenLastCalledWith({limit: 50, action: undefined, resource: "tool:echo"});
  });
});

describe("端点故障与空列表", () => {
  it("确实没有插件时才显示空态", async () => {
    mocks.plugins.mockImplementationOnce(async () => [] as never);
    await render();
    await openTab("plugins");
    await act(async () => {
      await Promise.resolve();
    });
    const html = document.body.innerHTML;
    expect(html).toContain("插件目录里没有可用插件");
    expect(html).not.toContain("插件目录加载失败");
  });

  it("插件接口失败时给「加载失败 + 重试」，不伪装成空目录", async () => {
    mocks.plugins.mockImplementationOnce(async () => {
      throw new Error("boom");
    });
    await render();
    await openTab("plugins");
    await act(async () => {
      await Promise.resolve();
    });

    let html = document.body.innerHTML;
    expect(html).toContain("插件目录加载失败");
    expect(html).not.toContain("插件目录里没有可用插件");

    // 重试：这次接口恢复，提示消失、列表出现
    clickByText("重试");
    await act(async () => {
      await Promise.resolve();
    });
    html = document.body.innerHTML;
    expect(html).not.toContain("插件目录加载失败");
    expect(html).toContain("v1.2.0");
  });

  it("钩子接口失败但插件正常时，只提示「状态未知」", async () => {
    mocks.pluginHooks.mockImplementationOnce(async () => {
      throw new Error("boom");
    });
    await render();
    await openTab("plugins");
    await act(async () => {
      await Promise.resolve();
    });

    const html = document.body.innerHTML;
    expect(html).toContain("钩子状态加载失败");
    expect(html).not.toContain("插件目录加载失败");
    // 插件本身照常展示——降级不等于整块不可用
    expect(html).toContain("v1.2.0");
  });

  it("MCP 接口失败时同样区分「空」与「不可用」", async () => {
    mocks.mcpServers.mockImplementationOnce(async () => {
      throw new Error("boom");
    });
    await render();
    await openTab("mcp");
    await act(async () => {
      await Promise.resolve();
    });

    const html = document.body.innerHTML;
    expect(html).toContain("MCP 服务器加载失败");
    expect(html).not.toContain("还没有声明或安装任何 MCP 服务器");
  });
});

function tool(overrides: Record<string, unknown> = {}) {
  return {
    id: "t1",
    name: "echo",
    description: "原样回显输入，用来确认工具链路是通的。",
    input_schema: {type: "object"},
    permissions: [],
    timeout_seconds: 10,
    execution_type: "builtin",
    enabled: true,
    default_allowed: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("已注册工具的介绍与分页", () => {
  it("每行显示工具用途与类型，而不只是名字", async () => {
    mocks.tools.mockResolvedValueOnce({
      items: [tool()],
      total: 1,
      limit: 10,
      offset: 0,
    } as never);
    await render();
    await openTab("registered");
    await act(async () => {
      await Promise.resolve();
    });

    const text = document.body.textContent ?? "";
    expect(text).toContain("原样回显输入");
    expect(text).toContain("builtin");
    expect(text).toContain("平台内建 · 默认放行");
  });

  it("按页取数：默认第一页，翻页带 offset", async () => {
    const firstPage = Array.from({length: 10}, (_, index) => tool({id: `t${index}`, name: `tool.${index}`}));
    mocks.tools
      .mockResolvedValueOnce({
        items: firstPage,
        total: 23,
        limit: 10,
        offset: 0,
      } as never)
      .mockResolvedValueOnce({
        items: [tool({id: "t10", name: "tool.10"})],
        total: 23,
        limit: 10,
        offset: 10,
      } as never);

    await render();
    await openTab("registered");
    await act(async () => {
      await Promise.resolve();
    });

    expect(mocks.tools).toHaveBeenLastCalledWith(0, 10, "");
    expect(document.body.textContent).toContain("共 23 个工具");

    const next = document.querySelector('button[aria-label="下一页"]');
    expect(next).toBeTruthy();
    act(() => {
      next?.dispatchEvent(new MouseEvent("click", {bubbles: true}));
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(mocks.tools).toHaveBeenLastCalledWith(10, 10, "");
    expect(document.body.textContent).toContain("tool.10");
  });
});

it("工作区插件入口展示目录、应用和市场，跳过其他工具请求", async () => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  const open = vi.fn();
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <ToolsPanel agents={AGENTS} me={ME} onError={vi.fn()} onOpenApp={open} />
      </PreferencesProvider>,
    );
  });
  expect(container.textContent).toContain("weather_card");
  expect(container.querySelector(".workspace-page > .workspace-tabs.plugin-subtabs")).not.toBeNull();
  expect(container.querySelector("#tab-registered")).toBeNull();
  expect(mocks.tools).not.toHaveBeenCalled();
  expect(mocks.mcpServers).not.toHaveBeenCalled();
  expect(mocks.pluginApps).toHaveBeenCalledTimes(1);
  clickByText("打开");
  expect(open).toHaveBeenCalledWith(expect.objectContaining({plugin: "demo", id: "dashboard"}));
  await openTab("market");
  expect(container.textContent).toContain("刷新");
});
