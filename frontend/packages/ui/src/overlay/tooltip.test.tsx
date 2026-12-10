import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {Tooltip} from "./tooltip";

/**
 * Tooltip：事件直接挂在子元素上（不额外包裹），默认 300ms 延迟，移开即关闭。
 */

let root: Root | null = null;

async function mount(ui: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(ui);
  });
  return container;
}

function target(container: HTMLElement) {
  return (container.querySelector("button") ??
    container.querySelector(".ui-tooltip-anchor")) as HTMLElement | null;
}

function hover(container: HTMLElement, type: "enter" | "leave") {
  const node = target(container);
  node?.dispatchEvent(new MouseEvent(type === "enter" ? "mouseover" : "mouseout", {bubbles: true}));
}

describe("Tooltip", () => {
  beforeEach(() => {
    (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
    vi.useFakeTimers();
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    document.body.innerHTML = "";
    vi.useRealTimers();
  });

  it("默认延迟 300ms 才显示", async () => {
    const container = await mount(
      <Tooltip title="提示内容">
        <button type="button">hover</button>
      </Tooltip>,
    );

    await act(async () => {
      hover(container, "enter");
    });
    expect(document.querySelector(".ui-tooltip")).toBeNull();

    await act(async () => {
      vi.advanceTimersByTime(320);
    });
    expect(document.querySelector(".ui-tooltip")?.textContent).toContain("提示内容");
  });

  it("openDelay=0 时立即显示，移开即关闭", async () => {
    const container = await mount(
      <Tooltip title="立即" openDelay={0}>
        <button type="button">hover</button>
      </Tooltip>,
    );

    await act(async () => {
      hover(container, "enter");
    });
    expect(document.querySelector(".ui-tooltip")?.textContent).toContain("立即");

    await act(async () => {
      hover(container, "leave");
    });
    expect(document.querySelector(".ui-tooltip")).toBeNull();
  });

  it("单个子元素时不额外包一层", async () => {
    const container = await mount(
      <Tooltip title="提示">
        <button type="button">plain</button>
      </Tooltip>,
    );
    expect(container.querySelector(".ui-tooltip-anchor")).toBeNull();
    expect(container.firstElementChild?.tagName).toBe("BUTTON");
  });

  it("title 为空时原样返回 children", async () => {
    const container = await mount(
      <Tooltip title={null}>
        <button type="button">plain</button>
      </Tooltip>,
    );
    expect(container.querySelector(".ui-tooltip-anchor")).toBeNull();
    expect(container.querySelector("button")?.textContent).toBe("plain");
  });
});
