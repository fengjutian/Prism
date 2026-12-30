import axe from "axe-core";
import {beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {renderToStaticMarkup} from "react-dom/server";
import {MemoryRouter} from "react-router-dom";
import {PreferencesProvider} from "../../preferences/Preferences";
import {SettingsPage} from "./SettingsPage";

/**
 * 设置页改成「左侧目录 + 右侧内容」之后，最容易坏的仍然不是样式而是结构：
 * 目录少一项、选中项和内容不同步、URL 参数不生效，都只有到真实窗口里才暴露。
 * 这里直接渲染一次，把目录项、默认分区和按需渲染钉住。
 */

function renderAt(url: string): string {
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[url]}>
      <PreferencesProvider>
        <SettingsPage />
      </PreferencesProvider>
    </MemoryRouter>,
  );
}

async function mountAt(url: string) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[url]}>
        <PreferencesProvider>
          <SettingsPage />
        </PreferencesProvider>
      </MemoryRouter>,
    ),
  );
  return {host, root};
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  // jsdom 没有 matchMedia；主题先固定成 light，避免走 prefers-color-scheme 分支。
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});

describe("设置页的左侧目录", () => {
  it("目录入口都在，点哪个才显示哪个", () => {
    const html = renderAt("/settings");
    for (const label of ["连接", "外观", "菜单", "快捷键", "关于"]) {
      expect(html).toContain(`>${label}</span>`);
    }
    // 默认只渲染「连接」；其余分区的内容不该同时出现在 DOM 里。
    expect(html).toContain("服务器连接");
    expect(html).not.toContain("外观与语言");
    expect(html).not.toContain("应用、对话与终端里的常用键盘操作。");
  });

  it("默认停在「连接」，不会一进来就落在空内容上", () => {
    const html = renderAt("/settings");
    expect(html).toContain('aria-current="page"');
    expect(html).toContain("服务器连接");
  });

  it("URL 的 section 决定初始分区", () => {
    expect(renderAt("/settings?section=appearance")).toContain("外观与语言");
    const shortcutsHtml = renderAt("/settings?section=shortcuts");
    expect(shortcutsHtml).toContain("查找当前对话");
    expect(shortcutsHtml).toContain("执行命令");
    expect(shortcutsHtml).toContain("<kbd>Ctrl</kbd>");
    expect(shortcutsHtml).toContain("<kbd>K</kbd>");
    const aboutHtml = renderAt("/settings?section=about");
    expect(aboutHtml).toContain("Prism Desktop");
    expect(aboutHtml).toContain("检查服务端更新");
    const navigationHtml = renderAt("/settings?section=navigation");
    expect(navigationHtml).toContain("左侧菜单");
    expect(navigationHtml).toContain("全部显示");
    expect(navigationHtml).toContain("Agent Studio");
  });

  it("旧的 ?tab= 链接继续能用", () => {
    expect(renderAt("/settings?tab=appearance")).toContain("外观与语言");
  });

  it("外观分区提供界面字体选择", async () => {
    localStorage.setItem("agent-platform.font-family", "noto-sans-sc");
    const {host, root} = await mountAt("/settings?section=appearance");
    try {
      const tab = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
        (el) => el.textContent === "界面字体",
      );
      expect(tab).toBeDefined();
      await act(async () => tab?.click());
      expect(host.textContent).toContain("界面字体");
      expect(host.textContent).toContain("思源黑体");
      expect(host.textContent).toContain("当前只保存在这台设备的浏览器里");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("外观分区提供全部主题", async () => {
    const {host, root} = await mountAt("/settings?section=appearance");
    try {
      const tab = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
        (el) => el.textContent === "主题",
      );
      expect(tab).toBeDefined();
      await act(async () => tab?.click());
      expect(host.textContent).toContain("浅色主题");
      expect(host.textContent).toContain("深色主题");
      for (const label of [
        "跟随系统",
        "浅色",
        "深色",
        "深黑蓝",
        "石墨黑",
        "暖阳米白",
        "深邃紫",
        "高对比",
        "Solarized Light",
        "Solarized Dark",
        "Nord 极夜",
        "Dracula",
        "Tokyo Night",
        "Catppuccin Latte",
        "Catppuccin Mocha",
        "森林绿",
        "海洋蓝",
        "樱花粉",
        "复古终端",
        "OLED 纯黑",
        "纸张阅读",
        "色觉友好",
      ]) {
        expect(host.textContent).toContain(label);
      }
      expect(host.innerHTML).toContain('value="midnight"');
      expect(host.innerHTML).toContain('value="graphite"');
      expect(host.innerHTML).toContain('value="warm"');
      expect(host.innerHTML).toContain('value="deep-purple"');
      expect(host.innerHTML).toContain('value="high-contrast"');
      expect(host.innerHTML).toContain('value="solarized-light"');
      expect(host.innerHTML).toContain('value="catppuccin-mocha"');
      expect(host.innerHTML).toContain('value="colorblind-safe"');
      expect(host.querySelectorAll(".prism-palette[data-theme]")).toHaveLength(22);
      const midnight = host.querySelector<HTMLElement>('.prism-palette[data-theme="midnight"]');
      await act(async () => midnight?.click());
      expect(document.documentElement.dataset.theme).toBe("midnight");
      expect(localStorage.getItem("agent-platform.theme")).toBe("midnight");
      expect(host.querySelector(".theme-canvas strong")?.textContent).toBe("深黑蓝");
      const radio = host.querySelector<HTMLElement>('.theme-choices [role="radio"][data-checked]');
      expect(radio).toBeTruthy();
      await act(async () => radio?.focus());
      await act(async () => {
        radio?.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowRight", bubbles: true}));
      });
      expect(document.documentElement.dataset.theme).toBe("graphite");
      const colors = host.querySelectorAll<HTMLElement>(".theme-basics .theme-choice");
      expect(colors).toHaveLength(32);
      expect(new Set(Array.from(colors, (color) => color.title)).size).toBe(32);
      await act(async () => colors[31].click());
      expect(localStorage.getItem("agent-platform.theme")).toBe("dark:#263d4b");
      expect(host.querySelector(".theme-canvas strong")?.textContent).toBe("墨蓝灰");
      await act(async () => colors[0].click());
      expect(localStorage.getItem("agent-platform.theme")).toBe("dark:#2563eb");
      const modes = host.querySelectorAll<HTMLElement>(".theme-mode");
      await act(async () => modes[1].click());
      expect(localStorage.getItem("agent-platform.theme")).toBe("light:#2563eb");
      const input = host.querySelector<HTMLInputElement>(".theme-custom input")!;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "#ffcc11");
        input.dispatchEvent(new Event("input", {bubbles: true}));
      });
      expect(host.querySelector(".theme-canvas strong")?.textContent).toBe("#ffcc11");
      await act(async () => host.querySelector<HTMLElement>(".theme-custom button")?.click());
      await act(async () => modes[0].click());
      expect(localStorage.getItem("agent-platform.theme")).toBe("system:#ffcc11");
      expect(document.documentElement.style.getPropertyValue("--accent")).toMatch(/^#/);
      await act(async () => host.querySelector<HTMLElement>(".theme-toolbar button")?.click());
      expect(localStorage.getItem("agent-platform.theme")).toBe("system");
      expect(document.documentElement.style.getPropertyValue("--accent")).toBe("");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("非法分区回落到「连接」，不渲染空面板", () => {
    expect(renderAt("/settings?section=nope")).toContain("服务器连接");
  });

  it("appearance settings pass an axe scan", async () => {
    const {host, root} = await mountAt("/settings?section=appearance");
    try {
      const result = await axe.run(host, {
        rules: {region: {enabled: false}, "color-contrast": {enabled: false}},
      });
      expect(result.violations).toEqual([]);
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
});
