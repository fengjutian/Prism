import {afterEach, describe, expect, it} from "vitest";
import {__resetPluginAppCache, __setPluginUiLoader, loadPluginApp} from "./pluginUi";

describe("plugin sidebar app loader", () => {
  afterEach(() => {
    __setPluginUiLoader({});
    __resetPluginAppCache();
  });

  it("rejects remote or traversal entry urls", async () => {
    await expect(loadPluginApp("demo", "app", "https://evil.example/app.js")).rejects.toThrow("同源路径");
    await expect(loadPluginApp("demo", "app", "/tools/plugins/demo/ui/../app.js")).rejects.toThrow(
      "同源路径",
    );
    await expect(loadPluginApp("demo", "app", "/other/plugins/demo/ui/app.js")).rejects.toThrow("同源路径");
  });

  it("loads a default-exported component from the same-origin entry", async () => {
    const seen: string[] = [];
    __setPluginUiLoader({
      fetchSource: async (url) => {
        seen.push(url);
        return "export default function App(){}";
      },
      importModule: async () => ({default: () => null}),
    });
    const component = await loadPluginApp("demo", "app", "/tools/plugins/demo/ui/app.js");
    expect(typeof component).toBe("function");
    expect(seen).toEqual(["/api/v1/tools/plugins/demo/ui/app.js"]);

    // 同一个应用只加载一次。
    await loadPluginApp("demo", "app", "/tools/plugins/demo/ui/app.js");
    expect(seen).toHaveLength(1);
  });

  it("rejects a module that does not export a component", async () => {
    __setPluginUiLoader({
      fetchSource: async () => "export const x = 1;",
      importModule: async () => ({}),
    });
    await expect(loadPluginApp("demo", "app", "/tools/plugins/demo/ui/app.js")).rejects.toThrow("React 组件");
  });
});
