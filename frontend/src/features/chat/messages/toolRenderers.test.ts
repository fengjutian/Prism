import {afterEach, beforeAll, describe, expect, it, vi} from "vitest";
import {act, createElement} from "react";
import {createRoot} from "react-dom/client";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {
  octopUiRenderer,
  resolveToolRenderer,
  ToolResultView,
  unwrapOctopUi,
} from "./toolRenderers";

// 只替换「插件目录 / 渲染器注册表」，其余行为用真实实现。
// 这个 mock 的核心是：renderer 为空时，ToolResultView 必须按工具名去查插件渲染器。
vi.mock("./pluginUi", async () => {
  const React = await import("react");
  return {
    usePluginUiMeta: (tool: string) =>
      tool === "chart_card" ? {entry: "ui/dist/index.js", version: "1.0.0"} : undefined,
    usePluginRenderer: (tool: string, meta: unknown, name: string | undefined) => {
      if (!meta || name !== tool) return undefined;
      return (props: {result: {data?: {title?: string}}}) =>
        React.createElement("div", {className: "plugin-view"}, props.result?.data?.title ?? "chart");
    },
  };
});

interface ViewProps {
  tool: string;
  status: string;
  result: unknown;
  renderer?: string;
  errorCode?: string;
  errorMessage?: string;
}

/** 渲染出来的容器，测试里直接查 DOM。 */
const roots: ReturnType<typeof createRoot>[] = [];

/**
 * 渲染一个工具结果视图。
 * 项目里没有 @testing-library/react，这里用 react-dom/client + act 手动挂载；
 * 视图依赖偏好上下文，所以外面套一层 PreferencesProvider。
 */
async function renderView(props: ViewProps): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(createElement(PreferencesProvider, null, createElement(ToolResultView, props)));
  });
  return container;
}

beforeAll(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  // jsdom 没实现 matchMedia，偏好主题和组件库的响应式观察都要用它。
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

afterEach(async () => {
  for (const root of roots.splice(0)) {
    await act(async () => {
      root.unmount();
    });
  }
  document.body.innerHTML = "";
});

describe("octop_ui envelope", () => {
  it("reads renderer and unwraps data from an object envelope", () => {
    const result = {octop_ui: {renderer: "chart_card", version: 1}, data: {title: "收入"}};
    expect(octopUiRenderer(result)).toBe("chart_card");
    expect(unwrapOctopUi(result)).toEqual({title: "收入"});
  });

  it("parses a JSON string envelope", () => {
    const result = JSON.stringify({
      octop_ui: {renderer: "chart_card"},
      data: {title: "成本"},
    });
    expect(octopUiRenderer(result)).toBe("chart_card");
    expect(unwrapOctopUi(result)).toEqual({title: "成本"});
  });

  it("leaves non-envelope results untouched", () => {
    const result = {data: {title: "plain"}};
    expect(octopUiRenderer(result)).toBeUndefined();
    expect(unwrapOctopUi(result)).toBe(result);
  });
});

describe("resolveToolRenderer", () => {
  it("falls back to json for empty or unknown names", () => {
    expect(resolveToolRenderer(undefined)).toBe("json");
    expect(resolveToolRenderer("")).toBe("json");
    expect(resolveToolRenderer("markdown")).toBe("json");
  });

  it("keeps the four supported renderers", () => {
    expect(resolveToolRenderer("json")).toBe("json");
    expect(resolveToolRenderer("table")).toBe("table");
    expect(resolveToolRenderer("keyvalue")).toBe("keyvalue");
    expect(resolveToolRenderer("text")).toBe("text");
  });
});

describe("ToolResultView", () => {
  it("shows the safe error code and message for a failed expert tool", async () => {
    const container = await renderView({
      tool: "spawn_subagent",
      status: "failed",
      result: null,
      errorCode: "model_provider_error",
      errorMessage: "专家模型暂时不可用",
    });

    expect(container.textContent).toContain("model_provider_error");
    expect(container.textContent).toContain("专家模型暂时不可用");
  });
  it("renders a readable JSON payload", async () => {
    const container = await renderView({tool: "echo", status: "succeeded", result: {text: "hi", count: 2}});

    expect(container.textContent).toContain('"text": "hi"');
    expect(container.textContent).toContain('"count": 2');
  });

  it("renders a table when the payload has the table shape", async () => {
    const container = await renderView({
      tool: "rows",
      status: "succeeded",
      renderer: "table",
      result: {
        columns: ["name", "value"],
        rows: [
          ["a", 1],
          ["b", 2],
        ],
      },
    });

    expect(container.querySelector("table")).not.toBeNull();
    expect(container.textContent).toContain("name");
    expect(container.textContent).toContain("b");
  });

  it("falls back to JSON when the table shape does not match", async () => {
    const container = await renderView({
      tool: "rows",
      status: "succeeded",
      renderer: "table",
      result: {items: [1, 2]},
    });

    expect(container.querySelector("table")).toBeNull();
    expect(container.textContent).toContain('"items"');
  });

  it("falls back to JSON when the keyvalue payload is an array", async () => {
    const container = await renderView({
      tool: "kv",
      status: "succeeded",
      renderer: "keyvalue",
      result: [1, 2],
    });

    expect(container.querySelector("table")).toBeNull();
    expect(container.textContent).toContain("[\n  1,\n  2\n]");
  });

  it("shows a plain text payload as is", async () => {
    const container = await renderView({
      tool: "echo",
      status: "succeeded",
      renderer: "text",
      result: "line1\nline2",
    });

    expect(container.textContent).toContain("line1");
    expect(container.textContent).toContain("line2");
    expect(container.querySelector("pre")?.style.whiteSpace).toBe("pre-wrap");
  });

  it("never interprets the payload as HTML", async () => {
    const container = await renderView({
      tool: "echo",
      status: "succeeded",
      renderer: "text",
      result: "<script>alert(1)</script>",
    });

    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain("<script>alert(1)</script>");
  });

  it("warns about a failed tool call", async () => {
    const container = await renderView({tool: "echo", status: "failed", result: {error: "boom"}});

    expect(container.textContent).toContain("echo");
    expect(container.textContent).toContain("failed");
  });
});

describe("plugin renderer fallback", () => {
  it("按工具名兜底：结果里没有 renderer 也能画插件界面", async () => {
    const container = await renderView({
      tool: "chart_card",
      status: "succeeded",
      renderer: "",
      result: {data: {title: "趋势"}},
    });

    expect(container.querySelector(".plugin-view")?.textContent).toBe("趋势");
  });

  it("没有插件界面时仍退回 JSON", async () => {
    const container = await renderView({tool: "echo", status: "succeeded", result: {a: 1}});

    expect(container.querySelector(".plugin-view")).toBeNull();
    expect(container.textContent).toContain('"a": 1');
  });
});

describe("core tool views", () => {
  it("renders write_todos as a checklist with progress", async () => {
    const container = await renderView({
      tool: "write_todos",
      status: "succeeded",
      result: {
        todos: [
          {content: "探索原站", status: "completed"},
          {content: "实现首页", status: "in_progress"},
          {content: "视觉校准", status: "pending"},
        ],
        counts: {pending: 1, in_progress: 1, completed: 1},
      },
    });

    expect(container.querySelectorAll(".tool-todo")).toHaveLength(3);
    expect(container.textContent).toContain("探索原站");
    expect(container.textContent).toContain("进行中");
    expect(container.querySelectorAll(".tool-todo-completed")).toHaveLength(1);
  });

  it("falls back to JSON when the todo payload is malformed", async () => {
    const container = await renderView({
      tool: "write_todos",
      status: "succeeded",
      result: {todos: ["not-an-object"]},
    });

    expect(container.querySelector(".tool-todo")).toBeNull();
    expect(container.textContent).toContain('"todos"');
  });

  it("renders send_file_to_user as a download card", async () => {
    const container = await renderView({
      tool: "send_file_to_user",
      status: "succeeded",
      result: {
        type: "image",
        artifact_id: "art-1",
        filename: "chart.png",
        size: 2048,
        note: "首页截图",
        download_url: "/api/v1/artifacts/art-1/download",
      },
    });

    expect(container.textContent).toContain("chart.png");
    expect(container.textContent).toContain("2.0 KB");
    expect(container.textContent).toContain("首页截图");
    expect(container.querySelector("button")).not.toBeNull();
  });

  it("renders image and video deliveries inline through an authenticated blob", async () => {
    const originalFetch = globalThis.fetch;
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    globalThis.fetch = vi.fn().mockResolvedValue({
      ok: true,
      blob: async () => new Blob(["media"], {type: "image/png"}),
    }) as unknown as typeof fetch;
    URL.createObjectURL = vi.fn(() => "blob:artifact");
    URL.revokeObjectURL = vi.fn();
    try {
      const image = await renderView({
        tool: "send_file_to_user",
        status: "succeeded",
        result: {type: "image", artifact_id: "art-image", filename: "chart.png", size: 10},
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      expect(image.querySelector("img.tool-delivery-media")?.getAttribute("src")).toBe("blob:artifact");

      const video = await renderView({
        tool: "send_file_to_user",
        status: "succeeded",
        result: {type: "video", artifact_id: "art-video", filename: "demo.mp4", size: 20},
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      const player = video.querySelector("video.tool-delivery-media");
      expect(player?.getAttribute("src")).toBe("blob:artifact");
      expect(player?.hasAttribute("controls")).toBe(true);
    } finally {
      globalThis.fetch = originalFetch;
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });
});
