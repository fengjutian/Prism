import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it} from "vitest";
import {Field} from "./field";
import {Input} from "./input";

/**
 * Field：必填星号 + 错误文案 + 无障碍属性透传（aria-required / aria-invalid / aria-describedby）。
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

describe("Field", () => {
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

  it("required 时显示星号并给控件加 aria-required", async () => {
    const container = await mount(
      <Field label="名称" required>
        <Input value="" onChange={() => {}} />
      </Field>,
    );
    expect(container.querySelector(".ui-field-required")?.textContent).toBe("*");
    expect(container.querySelector("input")?.getAttribute("aria-required")).toBe("true");
  });

  it("有 error 时：容器标记 is-invalid、控件带 aria-invalid 且指向错误文案", async () => {
    const container = await mount(
      <Field label="名称" error="不能为空">
        <Input value="" onChange={() => {}} />
      </Field>,
    );
    const input = container.querySelector("input");
    const error = container.querySelector(".ui-field-error");
    expect(container.querySelector(".ui-field")?.className).toContain("is-invalid");
    expect(input?.getAttribute("aria-invalid")).toBe("true");
    expect(input?.getAttribute("aria-describedby")).toBe(error?.getAttribute("id"));
    expect(error?.getAttribute("role")).toBe("alert");
  });

  it("error 存在时不再显示 extra 提示", async () => {
    const container = await mount(
      <Field label="名称" extra="最多 64 字符" error="不能为空">
        <Input value="" onChange={() => {}} />
      </Field>,
    );
    expect(container.querySelector(".ui-field-extra")).toBeNull();
    expect(container.querySelector(".ui-field-error")?.textContent).toBe("不能为空");
  });
});
