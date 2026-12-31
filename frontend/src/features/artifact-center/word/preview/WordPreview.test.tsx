import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {downloadArtifact, downloadWordPdf, request, renderWordDraft, saveResultBlob} from "../../../../api";
import {WordPreview} from "./WordPreview";
import * as pdfExport from "../rendering/browserPdf";
import {fetchArtifactBlob} from "../../../../api";
import {blankWord} from "../document/docxEditing";
import {inspectWordSource} from "./WordInsights";
import {unzipSync, zipSync, strToU8, strFromU8} from "fflate";

it("依据真实段落统计占位符、重复与标点问题，空白文档不计分", async () => {
  const bytes = await new Promise<Uint8Array>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = reject;
    reader.readAsArrayBuffer(blankWord("audit.docx"));
  });
  expect(inspectWordSource(bytes).checks).toEqual([
    [0, 0],
    [0, 0],
    [0, 0],
    [0, 0],
  ]);
  const files = unzipSync(bytes);
  const main = "word/document.xml";
  const line = "文档检查".repeat(9);
  files[main] = new Uint8Array(
    strToU8(
      strFromU8(files[main]).replace(
        "<w:r><w:t/></w:r>",
        [line, line, "{{name}}。。"]
          .map((value) => "<w:r><w:t>" + value + "</w:t></w:r>")
          .join("</w:p><w:p>"),
      ),
    ),
  );
  const info = inspectWordSource(zipSync(files));
  expect(info.characters).toBe(82);
  expect(info.checks[0]).toEqual([1, 3]);
  expect(info.checks[1]).toEqual([1, 2]);
  expect(info.checks[3]).toEqual([1, 3]);
});

const pdf = vi.hoisted(() => ({
  getPage: vi.fn(async (_page: number) => ({
    getViewport: () => ({width: 600, height: 800}),
    render: () => ({promise: Promise.resolve(), cancel: vi.fn()}),
    cleanup: vi.fn(),
  })),
  numPages: 2,
}));
vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({promise: Promise.resolve(pdf), destroy: vi.fn()}),
}));
vi.mock("../../../../api", () => ({
  api: {},
  downloadArtifact: vi.fn(),
  downloadWordPdf: vi.fn(),
  renderWordDraft: vi.fn(async () => ({
    type: "application/pdf",
    arrayBuffer: async () => new ArrayBuffer(1),
  })),
  saveResultBlob: vi.fn(),
  fetchArtifactBlob: vi.fn(async () => ({
    type: "application/pdf",
    arrayBuffer: async () => new ArrayBuffer(1),
  })),
  request: vi.fn(async () => ({
    total: 2,
    changes: [
      {change: "del", text: "Before"},
      {change: "ins", text: "After"},
    ],
  })),
}));
vi.mock("../../../../preferences/Preferences", () => ({usePreferences: () => ({t: (key: string) => key})}));

it("翻页、读取修订并分别下载 Word 和 PDF", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({} as CanvasRenderingContext2D);
  const container = document.createElement("div");
  const root = createRoot(container);
  async function click(text: string) {
    const button = Array.from(container.querySelectorAll("button")).find((item) => item.textContent === text);
    expect(button).toBeTruthy();
    await act(async () => button?.click());
  }
  try {
    await act(async () => root.render(<WordPreview id="r1" filename="report.docx" markdown="Draft" />));
    expect(container.textContent).toContain("Draft");
    await click("分页预览");
    await act(async () => vi.dynamicImportSettled());
    expect(pdf.getPage).toHaveBeenCalledWith(1);
    const viewport = container.querySelector<HTMLElement>(".ws-sheet[data-all-pages]")!;
    const frames = viewport.querySelectorAll(".ws-stream-frame");
    expect(frames).toHaveLength(2);
    viewport.setPointerCapture = vi.fn();
    viewport.hasPointerCapture = () => true;
    const mouse = (type: string, clientY: number) =>
      Object.assign(new MouseEvent(type, {bubbles: true, clientY}), {pointerId: 1, pointerType: "mouse"});
    const beforeDrag = viewport.scrollTop;
    await act(async () => {
      frames[0].querySelector("canvas")?.dispatchEvent(mouse("pointerdown", 230));
      viewport.dispatchEvent(mouse("pointermove", 110));
      viewport.dispatchEvent(mouse("lostpointercapture", 110));
      viewport.dispatchEvent(mouse("pointermove", 80));
    });
    expect(viewport.scrollTop).toBe(beforeDrag + 120);
    vi.spyOn(frames[0], "getBoundingClientRect").mockReturnValue({bottom: -10} as DOMRect);
    await act(async () => {
      viewport.dispatchEvent(new Event("scroll"));
    });
    expect(
      Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "下一页")?.disabled,
    ).toBe(true);
    await click("上一页");
    await click("下一页");
    expect(pdf.getPage).toHaveBeenCalledWith(2);
    await click("修订记录");
    expect(request).toHaveBeenCalledWith("/artifacts/r1/download?preview_revisions=true");
    expect(container.querySelector("del")?.textContent).toBe("Before");
    expect(container.querySelector("ins")?.textContent).toBe("After");
    await click("下载 Word");
    await click("下载 PDF");
    expect(downloadArtifact).toHaveBeenCalledWith("r1", "report.docx");
    expect(downloadWordPdf).toHaveBeenCalledWith("r1", "report.docx");
    let finishDownload!: (blob: Blob) => void;
    let finishPaint!: () => void;
    const paint = new Promise<void>((resolve) => {
      finishPaint = resolve;
    });
    vi.mocked(fetchArtifactBlob).mockReturnValueOnce(
      new Promise<Blob>((resolve) => {
        finishDownload = resolve;
      }),
    );
    pdf.getPage.mockClear().mockResolvedValueOnce({
      getViewport: () => ({width: 600, height: 800}),
      render: () => ({promise: paint, cancel: vi.fn()}),
      cleanup: vi.fn(),
    });
    await act(async () =>
      root.render(<WordPreview key="studio" id="r1" filename="report.docx" studio excerpt="Draft excerpt" />),
    );
    expect(container.textContent).toContain("Draft excerpt");
    await act(async () =>
      finishDownload({type: "application/pdf", arrayBuffer: async () => new ArrayBuffer(1)} as Blob),
    );
    await act(async () => vi.dynamicImportSettled());
    expect(pdf.getPage.mock.calls).toEqual([[1]]);
    await act(async () => finishPaint());
    expect(pdf.getPage).toHaveBeenCalledWith(2);
    expect(container.textContent).not.toContain("Draft excerpt");
    const toggle = container.querySelector<HTMLButtonElement>(".ws-tools [aria-expanded]");
    expect(container.querySelector(".ws-pages [aria-current]")).toBeTruthy();
    await act(async () => toggle?.click());
    expect(container.querySelector(".ws-pages")).toBeNull();
    await act(async () =>
      container.querySelector<HTMLButtonElement>('.ws-page-bar [aria-label="下一页"]')?.click(),
    );
    await act(async () => toggle?.click());
    expect(container.querySelectorAll(".ws-pages button")[1]?.getAttribute("aria-current")).toBe("page");
    expect(container.querySelectorAll(".ws-stream-frame")).toHaveLength(2);
    await click("单页阅读");
    await act(async () =>
      container.querySelector<HTMLButtonElement>('.ws-page-bar [aria-label="放大画布"]')?.click(),
    );
    expect(container.querySelector<HTMLCanvasElement>(".ws-sheet canvas")?.style.width).toBe("110%");
    await click("110%");
    expect(container.querySelector<HTMLCanvasElement>(".ws-sheet canvas")?.style.width).toBe("100%");
    expect(container.querySelectorAll(".ws-thumb")).toHaveLength(2);
    await click("连续滚动");
    expect(container.querySelectorAll(".ws-stream-frame")).toHaveLength(2);
    await click("适应页面");
    expect(container.querySelectorAll(".ws-fit-page .ws-stream-frame")).toHaveLength(2);
    const sheet = container.querySelector<HTMLElement>(".ws-fit-page")!;
    await act(async () => {
      sheet.dispatchEvent(new Event("scroll"));
    });
    expect(container.querySelectorAll(".ws-pages button")[0]?.getAttribute("aria-current")).toBe("page");
    Object.defineProperty(sheet, "clientHeight", {value: 600});
    vi.spyOn(sheet.children[0], "getBoundingClientRect").mockReturnValue(new DOMRect(0, -540, 420, 600));
    await act(async () => {
      sheet.dispatchEvent(new Event("scroll"));
    });
    expect(container.querySelectorAll(".ws-pages button")[1]?.getAttribute("aria-current")).toBe("page");
    const draft = new File(["draft"], "copy.docx");
    await act(async () => root.render(<WordPreview key="copy" draft={draft} filename={draft.name} />));
    await act(async () => vi.dynamicImportSettled());
    expect(renderWordDraft).toHaveBeenCalledWith(draft, expect.any(AbortSignal));
    expect(container.textContent).not.toContain("修订记录");
    await click("下一页");
    await click("下载 PDF");
    expect(saveResultBlob).toHaveBeenCalledWith(
      await vi.mocked(renderWordDraft).mock.results[0].value,
      "copy.pdf",
    );
    expect(renderWordDraft).toHaveBeenCalledTimes(1);
    const file = blankWord("offline.docx");
    const buf = await new Promise<ArrayBuffer>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result as ArrayBuffer);
      reader.onerror = reject;
      reader.readAsArrayBuffer(file);
    });
    Object.defineProperty(file, "arrayBuffer", {value: async () => buf});
    vi.mocked(fetchArtifactBlob).mockRejectedValueOnce(new Error()).mockResolvedValueOnce(file);
    await act(async () => root.render(<WordPreview key="offline" id="offline" filename="offline.docx" />));
    await act(async () => vi.dynamicImportSettled());
    await vi.waitFor(async () => {
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 10));
      });
      expect(container.querySelector("iframe")?.getAttribute("sandbox")).toBe("");
    });
    expect(container.textContent).toContain("浏览器版仅供阅读");
    const localPdf = new Blob(["%PDF-"], {type: "application/pdf"});
    const exportLocal = vi.spyOn(pdfExport, "browserPdf").mockResolvedValue(localPdf);
    await click("下载 PDF");
    expect(exportLocal).toHaveBeenCalledWith(expect.stringContaining("Content-Security-Policy"));
    expect(saveResultBlob).toHaveBeenLastCalledWith(localPdf, "offline.pdf");
    expect(downloadWordPdf).toHaveBeenCalledTimes(1);
  } finally {
    act(() => root.unmount());
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
