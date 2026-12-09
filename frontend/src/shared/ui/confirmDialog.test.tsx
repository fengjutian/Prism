import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {confirmDialog, UIApp} from "./kit";

/**
 * 命令式确认框：`confirmDialog()` 必须在 `<UIApp>` 宿主里把 Promise 与界面按钮接起来，
 * 否则调用方会一直悬着（原生 `window.confirm` 回退只在无宿主时生效）。
 */

let root: Root | null = null;

async function mountHost() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(
      <UIApp>
        <span />
      </UIApp>,
    );
  });
  return container;
}

async function clickButton(text: string) {
  const buttons = Array.from(document.querySelectorAll("button"));
  const target = buttons.find((button) => button.textContent?.trim() === text);
  await act(async () => {
    target?.click();
    await Promise.resolve();
  });
  return Boolean(target);
}

describe("confirmDialog", () => {
  beforeEach(() => {
    (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    document.body.innerHTML = "";
  });

  it("点确定返回 true", async () => {
    await mountHost();
    let pending: Promise<boolean> | null = null;
    await act(async () => {
      pending = confirmDialog({title: "确认删除？", danger: true});
      await Promise.resolve();
    });
    expect(await clickButton("确定")).toBe(true);
    await expect(pending).resolves.toBe(true);
  });

  it("点取消返回 false", async () => {
    await mountHost();
    let pending: Promise<boolean> | null = null;
    await act(async () => {
      pending = confirmDialog({title: "确认删除？"});
      await Promise.resolve();
    });
    expect(await clickButton("取消")).toBe(true);
    await expect(pending).resolves.toBe(false);
  });

  it("没有宿主时退化为 window.confirm", async () => {
    const spy = vi.spyOn(window, "confirm").mockReturnValue(true);
    await expect(confirmDialog({title: "确认？"})).resolves.toBe(true);
    expect(spy).toHaveBeenCalled();
    spy.mockRestore();
  });
});
