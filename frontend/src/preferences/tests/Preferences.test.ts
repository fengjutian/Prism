import {afterEach, beforeAll, beforeEach, describe, expect, it, vi} from "vitest";
import {act, createElement} from "react";
import {createRoot} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  preferences: vi.fn(async () => ({preferences: {}})),
  savePreferences: vi.fn(async () => ({preferences: {}})),
  me: vi.fn(async () => ({
    key_id: "k1",
    name: "n",
    role: "viewer",
    permissions: ["read"],
    platform_admin: false,
  })),
  getKey: vi.fn(() => ""),
  setKey: vi.fn(),
}));

vi.mock("../../api", () => ({
  api: {
    preferences: mocks.preferences,
    savePreferences: mocks.savePreferences,
    me: mocks.me,
  },
  readCsrfToken: () => "",
  tokenStore: {get: mocks.getKey, set: mocks.setKey},
}));

import {PreferencesProvider, usePreferences} from "../Preferences";
import {useAuth} from "../../stores/auth";

const roots: ReturnType<typeof createRoot>[] = [];

type PreferenceValue = ReturnType<typeof usePreferences>;

/**
 * 渲染一个只读偏好上下文的探针。
 *
 * **必须返回「活」的引用**：上下文值每次渲染都是新对象，
 * 渲染时抓一次快照的话，后面 setLanguage 改了也看不见。
 */
async function renderProbe(): Promise<{current: PreferenceValue}> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  const holder: {current: PreferenceValue | null} = {current: null};
  function Probe() {
    holder.current = usePreferences();
    return null;
  }
  await act(async () => {
    root.render(createElement(PreferencesProvider, null, createElement(Probe)));
  });
  if (!holder.current) throw new Error("探针没拿到偏好上下文");
  return holder as {current: PreferenceValue};
}

beforeAll(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  if (!window.matchMedia) {
    window.matchMedia = ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia;
  }
});

beforeEach(() => {
  mocks.preferences.mockReset();
  mocks.savePreferences.mockReset();
  mocks.me.mockReset();
  mocks.preferences.mockResolvedValue({preferences: {}});
  mocks.savePreferences.mockResolvedValue({preferences: {}});
  localStorage.clear();
  // 未登录：偏好只落本地，服务端不参与。
  useAuth.setState({token: "", me: null});
});

afterEach(async () => {
  await act(async () => {
    while (roots.length) roots.pop()?.unmount();
  });
  document.body.innerHTML = "";
});

describe("偏好远端同步", () => {
  it("未登录时不请求服务端", async () => {
    await renderProbe();
    expect(mocks.preferences).not.toHaveBeenCalled();
    expect(mocks.savePreferences).not.toHaveBeenCalled();
  });

  it("登录后拉一次服务端偏好并覆盖本地值", async () => {
    localStorage.setItem("agent-platform.language", "zh-CN");
    localStorage.setItem("agent-platform.theme", "light");
    mocks.preferences.mockResolvedValueOnce({preferences: {language: "en", theme: "dark"}});
    useAuth.setState({token: "token-1", me: null});

    const probe = await renderProbe();

    expect(mocks.preferences).toHaveBeenCalledTimes(1);
    expect(probe.current.language).toBe("en");
    expect(probe.current.theme).toBe("dark");
    // 拉下来的值不该又 PUT 回服务端。
    expect(mocks.savePreferences).not.toHaveBeenCalled();
  });

  it("改语言时写回服务端", async () => {
    useAuth.setState({token: "token-1", me: null});
    const probe = await renderProbe();

    await act(async () => {
      probe.current.setLanguage("en");
    });

    expect(mocks.savePreferences).toHaveBeenCalledWith({language: "en"});
    expect(probe.current.language).toBe("en");
  });

  it("菜单显隐会保存到本地并同步服务端", async () => {
    useAuth.setState({token: "token-1", me: null});
    const probe = await renderProbe();

    await act(async () => {
      probe.current.setHiddenNavItems(["skills", "usage"]);
    });

    expect(probe.current.hiddenNavItems).toEqual(["skills", "usage"]);
    expect(localStorage.getItem("agent-platform.hidden-nav-items")).toBe('["skills","usage"]');
    expect(mocks.savePreferences).toHaveBeenCalledWith({hidden_nav_items: ["skills", "usage"]});
  });

  it("字体会立即应用，并保存到本地和服务端", async () => {
    useAuth.setState({token: "token-1", me: null});
    const probe = await renderProbe();

    await act(async () => {
      probe.current.setFontFamily("noto-sans-sc");
    });

    expect(probe.current.fontFamily).toBe("noto-sans-sc");
    expect(document.documentElement.dataset.font).toBe("noto-sans-sc");
    expect(localStorage.getItem("agent-platform.font-family")).toBe("noto-sans-sc");
    expect(mocks.savePreferences).toHaveBeenCalledWith({font_family: "noto-sans-sc"});
  });

  it("服务端不可用时静默降级，本地偏好仍然生效", async () => {
    useAuth.setState({token: "token-1", me: null});
    mocks.preferences.mockRejectedValueOnce(new Error("network down"));

    const probe = await renderProbe();

    expect(probe.current.language).toBe("zh-CN");
    await act(async () => {
      probe.current.setLanguage("en");
    });
    expect(probe.current.language).toBe("en");
  });
});

describe("主题", () => {
  it.each([
    ["graphite", "dark"],
    ["warm", "light"],
    ["deep-purple", "dark"],
    ["high-contrast", "dark"],
    ["solarized-light", "light"],
    ["solarized-dark", "dark"],
    ["nord", "dark"],
    ["dracula", "dark"],
    ["tokyo-night", "dark"],
    ["catppuccin-latte", "light"],
    ["catppuccin-mocha", "dark"],
    ["forest", "dark"],
    ["emerald", "light"],
    ["ocean", "dark"],
    ["sakura", "light"],
    ["terminal", "dark"],
    ["oled", "dark"],
    ["paper", "light"],
    ["colorblind-safe", "light"],
  ] as const)("支持 %s 主题并归入 %s 色系", async (theme, scheme) => {
    localStorage.setItem("agent-platform.theme", theme);

    const probe = await renderProbe();

    expect(probe.current.theme).toBe(theme);
    expect(probe.current.resolvedTheme).toBe(theme);
    expect(document.documentElement.dataset.theme).toBe(theme);
    expect(document.documentElement.dataset.scheme).toBe(scheme);
    expect(probe.current.isDark).toBe(scheme === "dark");
  });

  it("深黑蓝落到 data-theme，并按深色系标 data-scheme", async () => {
    localStorage.setItem("agent-platform.theme", "midnight");

    const probe = await renderProbe();

    expect(probe.current.theme).toBe("midnight");
    expect(probe.current.resolvedTheme).toBe("midnight");
    // Monaco 这类只能二选一的地方靠 isDark 判断。
    expect(probe.current.isDark).toBe(true);
    expect(document.documentElement.dataset.theme).toBe("midnight");
    expect(document.documentElement.dataset.scheme).toBe("dark");
  });

  it("浅色不标深色系；切换主题会同步写本地与服务端", async () => {
    useAuth.setState({token: "token-1", me: null});
    const probe = await renderProbe();
    expect(probe.current.isDark).toBe(false);
    expect(document.documentElement.dataset.scheme).toBe("light");

    await act(async () => {
      probe.current.setTheme("midnight");
    });

    expect(document.documentElement.dataset.theme).toBe("midnight");
    expect(document.documentElement.dataset.scheme).toBe("dark");
    expect(localStorage.getItem("agent-platform.theme")).toBe("midnight");
    expect(mocks.savePreferences).toHaveBeenCalledWith({theme: "midnight"});
  });

  it("服务端返回不认识的旧值时不改主题", async () => {
    localStorage.setItem("agent-platform.theme", "light");
    mocks.preferences.mockResolvedValueOnce({preferences: {theme: "solarized"}});
    useAuth.setState({token: "token-1", me: null});

    const probe = await renderProbe();

    expect(probe.current.theme).toBe("light");
  });
});
