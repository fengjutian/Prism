import {afterEach, expect, it, vi} from "vitest";
import {downloadMessageWord} from "./api";

const invoke = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({invoke}));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("passes the original Word bytes to the desktop save dialog", async () => {
  vi.stubGlobal("__TAURI_INTERNALS__", {});
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(new Uint8Array([80, 75, 255]))));
  invoke.mockResolvedValueOnce("D:/reply.docx");
  expect(await downloadMessageWord("c", "m")).toBe("D:/reply.docx");
  expect(invoke).toHaveBeenCalledWith("save_word_document", {bytes: [80, 75, 255]});
});

it("skips generation when the browser picker is cancelled", async () => {
  vi.stubGlobal("showSaveFilePicker", vi.fn().mockRejectedValue(new DOMException("", "AbortError")));
  vi.stubGlobal("fetch", vi.fn());
  expect(await downloadMessageWord("c", "m")).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("waits for the browser to finish writing and propagates close errors", async () => {
  vi.stubGlobal("showSaveFilePicker", async () => ({
    name: "reply.docx",
    createWritable: async () => new WritableStream({close: () => Promise.reject(new Error("disk full"))}),
  }));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("docx")));
  await expect(downloadMessageWord("c", "m")).rejects.toThrow("disk full");
});
