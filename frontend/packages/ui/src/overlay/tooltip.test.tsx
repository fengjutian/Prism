import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {Tooltip} from "./tooltip";

/**
 * Tooltip：默认 300ms 延迟打开，传 0 立即打开；移开即关闭。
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

function hover(container: HTMLElement, type: "enter" | "leave") {
  const anchor = container.querySelector(".ui-tooltip-anchor");
  const event = new MouseEvent(type === "enter" ? "mouseover" : "mouseout", {bubbles: true});
  anchor?.dispatchEvent(event);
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

  it("title 为空时不渲染外层包裹（不影响布局）", async () => {
    const container = await mount(
      <Tooltip title={null}>
        <button type="button">plain</button>
      </Tooltip>,
    );
    expect(container.querySelector(".ui-tooltip-anchor")).toBeNull();
    expect(container.querySelector("button")?.textContent).toBe("plain");
  });
});
