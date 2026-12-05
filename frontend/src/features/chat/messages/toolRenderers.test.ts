import {afterEach, beforeAll, describe, expect, it} from "vitest";
import {act, createElement} from "react";
import {createRoot} from "react-dom/client";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {resolveToolRenderer, ToolResultView} from "./toolRenderers";

interface ViewProps {
  tool: string;
  status: string;
  result: unknown;
  renderer?: string;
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
