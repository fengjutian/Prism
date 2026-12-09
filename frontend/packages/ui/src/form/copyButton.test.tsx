import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {CopyButton} from "./copyButton";
import {enUS, UiLocaleProvider} from "../internal/locale";

/**
 * 复制按钮：写剪贴板 → 切“已复制” → 定时复位；失败时走 onError 且不改状态。
 */

let root: Root | null = null;
const writeText = vi.fn<(text: string) => Promise<void>>();

async function mount(ui: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(ui);
  });
  return container;
}

function button(container: HTMLElement) {
  return container.querySelector("button") as HTMLButtonElement;
}

describe("CopyButton", () => {
  beforeEach(() => {
    (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
    writeText.mockReset();
    writeText.mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: {writeText},
      configurable: true,
      writable: true,
    });
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    document.body.innerHTML = "";
  });

  it("点击后写入剪贴板并切换为已复制", async () => {
    const container = await mount(<CopyButton value="artifact-1" label="复制 ID" />);
    expect(button(container).textContent).toContain("复制 ID");

    await act(async () => {
      button(container).click();
      await Promise.resolve();
    });

    expect(writeText).toHaveBeenCalledWith("artifact-1");
    expect(button(container).textContent).toContain("已复制");
  });

  it("跟随 UiLocaleProvider 切换文案", async () => {
    const container = await mount(
      <UiLocaleProvider locale={enUS}>
        <CopyButton value="x" label="Copy ID" />
      </UiLocaleProvider>,
    );
    await act(async () => {
      button(container).click();
      await Promise.resolve();
    });
    expect(button(container).textContent).toContain("Copied");
  });

  it("剪贴板失败时调用 onError 且保持原文案", async () => {
    writeText.mockRejectedValueOnce(new Error("denied"));
    const onError = vi.fn();
    const container = await mount(<CopyButton value="y" label="复制" onError={onError} />);

    await act(async () => {
      button(container).click();
      await Promise.resolve();
    });

    expect(onError).toHaveBeenCalled();
    expect(button(container).textContent).toContain("复制");
  });
});
