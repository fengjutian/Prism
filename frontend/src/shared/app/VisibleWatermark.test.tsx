import {afterEach, beforeEach, describe, expect, it} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

import {VisibleWatermark} from "./VisibleWatermark";

const roots: Root[] = [];

async function render() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(<VisibleWatermark scope="合同.docx" level="L3" />);
  });
  return container;
}

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("可见水印", () => {
  it("展示资源与级别，且对读屏隐藏", async () => {
    const container = await render();
    const layer = container.querySelector(".visible-watermark");
    expect(layer?.getAttribute("aria-hidden")).toBe("true");
    const spans = container.querySelectorAll(".visible-watermark span");
    expect(spans.length).toBeGreaterThan(0);
    expect(spans[0].textContent).toContain("合同.docx");
    expect(spans[0].textContent).toContain("L3");
  });
});
