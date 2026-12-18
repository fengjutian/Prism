import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it} from "vitest";
import {Input} from "./input";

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

describe("Input", () => {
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

  it("hidden 时连外层输入框容器一起隐藏", async () => {
    const container = await mount(<Input hidden type="file" aria-label="上传头像" />);
    expect(container.querySelector(".ui-input-wrap")?.hasAttribute("hidden")).toBe(true);
    expect(container.querySelector("input")?.hasAttribute("hidden")).toBe(true);
  });

  it("未传 hidden 时外层容器保持可见", async () => {
    const container = await mount(<Input value="" onChange={() => {}} />);
    expect(container.querySelector(".ui-input-wrap")?.hasAttribute("hidden")).toBe(false);
  });
});
