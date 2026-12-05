import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act, createElement, type ReactNode} from "react";
import {createRoot} from "react-dom/client";
import {PluginUiBoundary} from "./PluginUiBoundary";
import {
  __resetPluginUiCatalog,
  __setPluginUiLoader,
  getPluginRenderer,
  loadPluginUi,
  registerPluginRenderer,
  subscribePluginUi,
} from "./pluginUi";

describe("渲染器注册表", () => {
  afterEach(() => {
    __setPluginUiLoader({});
  });

  it("按插件命名空间隔离", () => {
    const a = () => null;
    const b = () => null;
    registerPluginRenderer("alpha", "card", a);
    registerPluginRenderer("beta", "card", b);

    expect(getPluginRenderer("alpha", "card")).toBe(a);
    expect(getPluginRenderer("beta", "card")).toBe(b);
    expect(getPluginRenderer("gamma", "card")).toBeUndefined();
  });

  it("空名字或非函数组件被忽略", () => {
    registerPluginRenderer("alpha", "  ", () => null);
    registerPluginRenderer("alpha", "bad", undefined as unknown as () => null);
    expect(getPluginRenderer("alpha", "  ")).toBeUndefined();
    expect(getPluginRenderer("alpha", "bad")).toBeUndefined();
  });

  it("注册时通知订阅者", () => {
    const listener = vi.fn();
    const off = subscribePluginUi(listener);
    registerPluginRenderer("alpha", "card", () => null);
    expect(listener).toHaveBeenCalledTimes(1);
    off();
    registerPluginRenderer("alpha", "other", () => null);
    expect(listener).toHaveBeenCalledTimes(1);
  });
});

describe("loadPluginUi", () => {
  beforeEach(() => {
    __setPluginUiLoader({});
    __resetPluginUiCatalog();
  });

  it("执行 setup(host) 并注册渲染器", async () => {
    const fetchSource = vi.fn(async (_url: string) => "export default function setup(){}");
    __setPluginUiLoader({
      fetchSource,
      importModule: async () => ({
        default: (host: {registerRenderer: (name: string, component: () => null) => void}) =>
          host.registerRenderer("weather", () => null),
      }),
    });

    await loadPluginUi("weather", "ui/dist/index.js", "1.2.0");
    expect(fetchSource).toHaveBeenCalledTimes(1);
    expect(fetchSource.mock.calls[0][0]).toContain("/tools/plugins/weather/ui/ui/dist/index.js");
    expect(getPluginRenderer("weather", "weather")).toBeTypeOf("function");
  });

  it("支持导出 renderers 对象", async () => {
    __setPluginUiLoader({
      fetchSource: async () => "",
      importModule: async () => ({renderers: {card: () => null}}),
    });
    await loadPluginUi("plain", "ui/index.js");
    expect(getPluginRenderer("plain", "card")).toBeTypeOf("function");
  });

  it("同一个插件只取一次源码", async () => {
    const fetchSource = vi.fn(async () => "");
    __setPluginUiLoader({
      fetchSource,
      importModule: async () => ({default: () => undefined}),
    });

    await Promise.all([
      loadPluginUi("dup", "ui/index.js"),
      loadPluginUi("dup", "ui/index.js"),
      loadPluginUi("dup", "ui/index.js"),
    ]);
    expect(fetchSource).toHaveBeenCalledTimes(1);
  });

  it("没有 setup 也没有 renderers 时抛错", async () => {
    __setPluginUiLoader({
      fetchSource: async () => "",
      importModule: async () => ({}),
    });
    await expect(loadPluginUi("broken", "ui/index.js")).rejects.toThrow(/setup/);
  });

  it("宿主全局变量在导入前就位", async () => {
    let seen: unknown;
    __setPluginUiLoader({
      fetchSource: async () => "",
      importModule: async () => {
        seen = (window as unknown as Record<string, unknown>).__OAOS_REACT__;
        return {default: () => undefined};
      },
    });
    await loadPluginUi("globals", "ui/index.js");
    expect(seen).toBeTruthy();
  });
});

describe("PluginUiBoundary", () => {
  const roots: ReturnType<typeof createRoot>[] = [];

  afterEach(async () => {
    for (const root of roots.splice(0)) {
      await act(async () => {
        root.unmount();
      });
    }
    document.body.innerHTML = "";
  });

  async function render(node: ReactNode): Promise<HTMLElement> {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    roots.push(root);
    await act(async () => {
      root.render(node);
    });
    return container;
  }

  it("插件组件抛错时退回 fallback", async () => {
    (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const Boom = () => {
      throw new Error("插件炸了");
    };

    const container = await render(
      createElement(PluginUiBoundary, {
        fallback: createElement("pre", null, "fallback-json"),
        children: createElement(Boom),
      }),
    );

    expect(container.textContent).toContain("fallback-json");
    error.mockRestore();
    warn.mockRestore();
  });

  it("正常组件原样渲染", async () => {
    const container = await render(
      createElement(PluginUiBoundary, {
        fallback: createElement("pre", null, "fallback-json"),
        children: createElement("div", null, "插件界面"),
      }),
    );
    expect(container.textContent).toContain("插件界面");
  });
});
