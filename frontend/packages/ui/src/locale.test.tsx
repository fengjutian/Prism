import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it} from "vitest";
import {enUS, Modal, Pagination, UiLocaleProvider} from "./kit";

/**
 * 设计系统文案可替换：宿主用 `<UiLocaleProvider locale={enUS}>` 包一层即可切换，
 * 组件本身不依赖任何业务 i18n（这是抽成独立包的前提）。
 */

let root: Root | null = null;

async function mount(ui: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(ui);
  });
}

function buttonTexts() {
  return Array.from(document.querySelectorAll("button")).map((button) => button.textContent?.trim());
}

describe("UiLocaleProvider", () => {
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

  it("默认中文", async () => {
    await mount(
      <Modal open title="标题" onCancel={() => {}} onOk={() => {}}>
        body
      </Modal>,
    );
    expect(buttonTexts()).toContain("确定");
    expect(buttonTexts()).toContain("取消");
  });

  it("换成英文后确认框与分页文案跟随", async () => {
    await mount(
      <UiLocaleProvider locale={enUS}>
        <Modal open title="Title" onCancel={() => {}} onOk={() => {}}>
          body
        </Modal>
        <Pagination current={1} pageSize={20} total={100} onChange={() => {}} />
      </UiLocaleProvider>,
    );

    expect(buttonTexts()).toContain("OK");
    expect(buttonTexts()).toContain("Cancel");

    const select = document.querySelector(".ui-pagination-size .ui-select-trigger");
    expect(select?.getAttribute("aria-label")).toBe("Rows per page");
    expect(select?.textContent).toContain("20 / page");
  });
});
