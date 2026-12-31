import {it, expect, vi} from "vitest";
import {blankWord, openDocx} from "../document/docxEditing";
import {browserPaper, resolveRender} from "./wordRendering";
import {renderWordDraft} from "../../../../api";
import {wordPagesPdf} from "./browserPdf";
const invoke = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({invoke}));
vi.mock("../../../../desktop/runtime", () => ({isTauri: () => true}));
vi.mock("../../../../api", () => ({
  renderWordDraft: vi.fn(async () => {
    throw new Error();
  }),
}));
it("tries native engines in order then service and browser, keeping manual choices offline", async () => {
  const file = new File(["sample"], "sample.docx");
  Object.defineProperty(file, "arrayBuffer", {value: async () => new ArrayBuffer(1)});
  invoke.mockImplementation(async (cmd: string) => {
    if (cmd === "word_renderers") return ["wps", "libre", "word"];
    throw new Error();
  });
  const progress = vi.fn();
  const signal = new AbortController().signal;
  expect((await resolveRender(file, "auto", signal, progress)).name).toBe("browser");
  expect(progress.mock.calls.flat()).toEqual(["word", "wps", "libre", "server", "browser"]);
  await expect(resolveRender(file, "word", signal, progress)).rejects.toThrow();
  expect((await resolveRender(file, "browser", signal, progress)).name).toBe("browser");
  expect(renderWordDraft).toHaveBeenCalledTimes(1);
});
it("rejects invalid and truncated native page streams before saving a PDF", async () => {
  const data = new ArrayBuffer(28);
  const view = new DataView(data);
  await expect(wordPagesPdf(data)).rejects.toThrow();
  view.setUint32(0, 0x50575231);
  view.setUint32(4, 501, true);
  await expect(wordPagesPdf(data)).rejects.toThrow();
  view.setUint32(4, 1, true);
  view.setFloat64(8, 612, true);
  view.setFloat64(16, 792, true);
  view.setUint32(24, 1024, true);
  await expect(wordPagesPdf(data)).rejects.toThrow();
});
it("renders a real DOCX locally with restrictive page policy", async () => {
  const file = blankWord("local.docx");
  const bytes = await new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = reject;
    reader.readAsArrayBuffer(file);
  });
  const packed = openDocx(new Uint8Array(bytes)).pack(new Map([[0, "Prism offline"]]));
  Object.defineProperty(file, "arrayBuffer", {value: async () => packed.buffer});
  const html = await browserPaper(file);
  expect(html).toContain("Prism offline");
  expect(html).toContain("default-src 'none'");
});
