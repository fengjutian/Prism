import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => {
  class MockApiError extends Error {
    readonly status: number;
    readonly failure: string;
    constructor(message: string, status: number, failure = "") {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.failure = failure;
    }
  }
  return {request: vi.fn(), MockApiError};
});

vi.mock("../../../api", () => ({
  ApiError: mocks.MockApiError,
  request: mocks.request,
  api: {},
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../../preferences/Preferences";
import {TextAssist} from "./TextAssist";

const roots: Root[] = [];

function button(container: HTMLElement, label: string): HTMLButtonElement {
  const hit = [...container.querySelectorAll("button")].find((element) =>
    element.textContent?.includes(label),
  );
  if (!hit) throw new Error(`没有找到按钮：${label}`);
  return hit as HTMLButtonElement;
}

async function render(props: Partial<Parameters<typeof TextAssist>[0]> = {}): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <TextAssist agentId="agent-1" kind="draft" source="南京的简介" onApply={vi.fn()} {...props} />
      </PreferencesProvider>,
    );
  });
  return container;
}

/** 弹窗走 portal，挂在 document.body 上；这里按文案找按钮并点击。 */
async function click(label: string): Promise<void> {
  const hit = [...document.body.querySelectorAll("button")].find((element) =>
    element.textContent?.includes(label),
  );
  if (!hit) throw new Error(`没有找到按钮：${label}`);
  await act(async () => {
    hit.dispatchEvent(new MouseEvent("click", {bubbles: true}));
  });
}

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  mocks.request.mockReset();
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("草稿润色", () => {
  it("草稿为空时入口不可点", async () => {
    const container = await render({source: "   "});
    expect(button(container, "润色草稿").disabled).toBe(true);
  });

  it("生成的建议可确认后回填草稿", async () => {
    mocks.request.mockResolvedValue({text: "南京简介（润色版）"});
    const onApply = vi.fn(async () => undefined);
    await render({onApply});
    await click("润色草稿");

    expect(mocks.request).toHaveBeenCalledWith(
      "/agents/agent-1/text-assist",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({kind: "draft", draft: "南京的简介"}),
      }),
    );
    expect(document.body.textContent).toContain("南京简介（润色版）");

    await click("应用建议");
    expect(onApply).toHaveBeenCalledWith("南京简介（润色版）");
  });

  it("后端缺路由时给可行动的提示，而不是甩 ApiError 原文", async () => {
    mocks.request.mockRejectedValue(new mocks.MockApiError("Not Found", 404));
    await render();
    await click("润色草稿");

    const text = document.body.textContent ?? "";
    expect(text).toContain("重启");
    expect(text).not.toContain("ApiError");
    // 没有预览就不能应用
    expect(
      [...document.body.querySelectorAll("button")].some(
        (element) => element.textContent?.includes("应用建议") && (element as HTMLButtonElement).disabled,
      ),
    ).toBe(true);
  });

  it("弹窗打开后原文被改动，只能重新生成不能应用", async () => {
    mocks.request.mockResolvedValue({text: "旧建议"});
    const onApply = vi.fn();
    const container = await render({onApply});
    await click("润色草稿");

    // 模拟用户在输入框里继续改草稿：source 变化后组件重新渲染。
    const root = roots[0];
    await act(async () => {
      root.render(
        <PreferencesProvider>
          <TextAssist agentId="agent-1" kind="draft" source="南京的简介（改过）" onApply={onApply} />
        </PreferencesProvider>,
      );
    });
    expect(document.body.textContent).toContain("原文已变化");
    expect(button(document.body as unknown as HTMLElement, "应用建议").disabled).toBe(true);
    expect(container).toBeTruthy();
  });
});
