import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import {OfficeExport} from "./OfficeExport";
import {LocalService} from "./LocalService";
const {invoke, save, error, render} = vi.hoisted(() => ({
  invoke: vi.fn(),
  save: vi.fn(),
  error: vi.fn(),
  render: vi.fn(),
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
