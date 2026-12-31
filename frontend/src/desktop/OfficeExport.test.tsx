import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import {OfficeExport} from "./OfficeExport";
import {LocalService} from "./LocalService";
const {invoke, save, error, render, destroy} = vi.hoisted(() => ({
  invoke: vi.fn(),
  destroy: vi.fn(async () => {}),
  save: vi.fn(),
  error: vi.fn(),
  render: vi.fn(),
}));
vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({promise: Promise.resolve({numPages: 2}), destroy}),
}));
vi.mock("../features/artifact-center/word/preview/WordPageCanvas", () => ({
  WordPageCanvas: ({index}: {index: number}) => <span data-page={index} />,
}));
vi.mock("@tauri-apps/api/core", () => ({invoke}));
vi.mock("../api", () => ({saveResultBlob: save}));
vi.mock("../stores/ui", () => ({useUi: {getState: () => ({setError: error})}}));
vi.mock("./runtime", () => ({isTauri: () => true}));
vi.mock("../preferences/Preferences", () => ({usePreferences: () => ({t: (key: string) => key})}));
vi.mock("../features/artifact-center/word/rendering/wordRendering", () => ({
  detectEngines: async () => ["word"],
  resolveRender: render,
}));

it.each(["docx", "xlsx", "pptx", "vsdx", "busy"])(
  "exports the original through the desktop bridge (%s)",
  async (kind) => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const host = document.createElement("div");
    const root = createRoot(host);
    const ext = kind === "busy" ? "xlsx" : kind;
    const file = new File(["source"], `original.${ext}`);
    const bytes = new ArrayBuffer(12);
    Object.defineProperty(file, "arrayBuffer", {value: async () => bytes});
    if (kind === "busy") invoke.mockRejectedValueOnce("OFFICE_BUSY");
    else if (kind === "docx") render.mockResolvedValueOnce({blob: new Blob(["%PDF-"])});
    else invoke.mockResolvedValueOnce(bytes);
    try {
      await act(async () => root.render(<OfficeExport file={file} name={file.name} />));
      await act(async () => host.querySelector("button")?.click());
      if (kind === "busy") {
        expect(error).toHaveBeenCalled();
        expect(save).not.toHaveBeenCalled();
      } else {
        expect(save).toHaveBeenCalledWith(expect.any(Blob), "original.pdf");
        if (kind === "docx") expect(render).toHaveBeenCalled();
        else
          expect(invoke).toHaveBeenCalledWith("export_office_pdf", bytes, {
            headers: {"x-prism-format": kind},
          });
      }
    } finally {
      await act(async () => root.unmount());
      vi.unstubAllGlobals();
      vi.clearAllMocks();
    }
  },
);

it("never offers process controls for an external backend", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  const root = createRoot(host);
  invoke.mockResolvedValueOnce({status: "external", pid: null});
  try {
    await act(async () => root.render(<LocalService />));
    expect(host.textContent).toContain("由外部管理");
    expect(host.textContent).not.toContain("启动服务");
    expect(invoke).toHaveBeenCalledWith("desktop_service", {action: "status"});
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  }
});

it("exports a diagnostic snapshot only on request", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  const root = createRoot(host);
  invoke
    .mockResolvedValueOnce({status: "external", pid: null})
    .mockResolvedValueOnce({schema: 1, office_engines: ["excel"]});
  save.mockResolvedValueOnce("report.json");
  try {
    await act(async () => root.render(<LocalService />));
    expect(save).not.toHaveBeenCalled();
    await act(async () =>
      Array.from(host.querySelectorAll("button"))
        .find((b) => b.textContent === "导出诊断报告")
        ?.click(),
    );
    expect(invoke).toHaveBeenCalledWith("desktop_diagnostics");
    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({type: "application/json"}),
      expect.stringMatching(/^Prism-diagnostics-.*\.json$/),
    );
    expect(host.textContent).toContain("诊断报告已保存。");
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  }
});

it.each(["xlsx", "pptx", "vsdx", "docx"])("previews %s and saves the same conversion", async (ext) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
      unobserve() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const file = new File(["source"], `source.${ext}`);
  Object.defineProperty(file, "arrayBuffer", {value: async () => new ArrayBuffer(10)});
  if (ext === "docx") render.mockResolvedValueOnce({blob: new Blob(["%PDF-"])});
  else invoke.mockResolvedValueOnce(new ArrayBuffer(10));
  async function click(label: string) {
    const button = Array.from(document.querySelectorAll("button")).find(
      (b) => b.textContent === label || b.getAttribute("aria-label") === label,
    );
    expect(button, label).toBeDefined();
    await act(async () => button?.click());
  }
  try {
    await act(async () => root.render(<OfficeExport file={file} name={file.name} />));
    await click("原稿预览（本地）");
    await act(async () => {
      await vi.dynamicImportSettled();
    });
    expect(save).not.toHaveBeenCalled();
    expect(document.querySelector("[data-page]")?.getAttribute("data-page")).toBe("1");
    await click("下一页");
    expect(document.querySelector("[data-page]")?.getAttribute("data-page")).toBe("2");
    await click("保存 PDF");
    expect(save).toHaveBeenCalledWith(expect.any(Blob), "source.pdf");
    expect(ext === "docx" ? render : invoke).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  }
});
