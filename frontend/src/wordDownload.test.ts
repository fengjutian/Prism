import {afterEach, expect, it, vi} from "vitest";
import {downloadArtifact, downloadMessageWord, downloadWorkspaceFile} from "./api";

const invoke = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({invoke}));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("saves the selected artifact version with its UTF-8 filename and original bytes", async () => {
  vi.stubGlobal("__TAURI_INTERNALS__", {});
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(new Uint8Array([80, 0, 255]))));
  invoke.mockResolvedValueOnce("D:/图.vsdx");
  expect(await downloadArtifact("v/4", "output/图.vsdx")).toBe("D:/图.vsdx");
  expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/artifacts/v%2F4/download"), expect.anything());
  expect(invoke.mock.calls[0][0]).toBe("save_result_file");
  expect(new Uint8Array(invoke.mock.calls[0][1])).toEqual(
    new Uint8Array([...new TextEncoder().encode("图.vsdx"), 0, 80, 0, 255]),
  );
});

it("returns cancellation for workspace files and skips the picker on a failed request", async () => {
  vi.stubGlobal("__TAURI_INTERNALS__", {});
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(new Response("body"))
      .mockResolvedValueOnce(new Response("denied", {status: 403})),
  );
  invoke.mockResolvedValueOnce(null);
  expect(await downloadWorkspaceFile("a", "out/file.txt", "file.txt")).toBeNull();
  await expect(downloadArtifact("v", "file.txt")).rejects.toThrow();
  expect(invoke).toHaveBeenCalledTimes(1);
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
    createWritable: async () => ({write: vi.fn(), close: () => Promise.reject(new Error("disk full"))}),
  }));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("docx")));
  await expect(downloadMessageWord("c", "m")).rejects.toThrow("disk full");
});
