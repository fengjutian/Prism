import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {VisioDrawing} from "./VisioDrawing";

vi.mock("./visioPreview", () => ({
  drawingPages: () => [{flow: {lanes: ["员工"], nodes: [{id: "a", text: "申请", lane: 1}], edges: []}}],
}));

it("keeps quick edits through collapse and restores cleared instructions", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const file = new File(["test"], "test.vsdx");
  Object.defineProperty(file, "arrayBuffer", {value: async () => new ArrayBuffer(1)});
  async function click(label: string) {
    const b = Array.from(host.querySelectorAll("button")).find(
      (el) => el.textContent?.includes(label) || el.getAttribute("aria-label") === label,
    );
    expect(b, label).toBeDefined();
    await act(async () => b?.click());
  }
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryRouter>
            <VisioDrawing source={file} close={vi.fn()} />
          </MemoryRouter>
        </PreferencesProvider>,
      ),
    );
    expect(host.textContent).toContain("插入节点引用");
    await click("整理布局");
    await click("优化连线");
    const value = () => host.querySelector("textarea")?.value;
    const draft = value();
    expect(draft).toContain("对齐节点");
    expect(draft).toContain("整理连线");
    await click("收起修改面板");
    expect(value()).toBeUndefined();
    await click("展开修改面板");
    expect(value()).toBe(draft);
    await click("清空要求");
    expect(value()).toBe("");
    await click("撤销输入");
    expect(value()).toBe(draft);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
