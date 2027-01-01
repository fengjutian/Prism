// @vitest-environment node
import {IDBFactory, IDBObjectStore} from "fake-indexeddb";
import type {IWorkbookData} from "@univerjs/presets";
import {beforeEach, afterEach, it, vi, expect} from "vitest";
import {draftStore} from "./gridDraft";

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function fixture(size = 300) {
  const cellData = Object.fromEntries(Array.from({length: size}, (_, i) => [i, {0: {v: i}}]));
  return {sheetOrder: ["s"], sheets: {s: {name: "Orders", cellData}}} as unknown as IWorkbookData;
}
it("writes only the changed block and metadata for a single edit in 10000 rows", async () => {
  const original = fixture(10000);
  await draftStore("orders", original);
  const put = vi.spyOn(IDBObjectStore.prototype, "put");
  const edited = structuredClone(original);
  edited.sheets.s!.cellData![150][0] = {v: 42};
  await draftStore("orders", edited);
  expect(put.mock.calls.map((call) => call[1])).toEqual([["orders", "s", 1], "orders"]);
  expect(await draftStore("orders")).toEqual(edited);
});
it("removes deleted rows, blocks and sheets, and clears all records", async () => {
  const original = fixture();
  await draftStore("rows", original);
  const next = fixture(149);
  delete next.sheets.s!.cellData![1];
  await draftStore("rows", next);
  expect(await draftStore("rows")).toEqual(next);
  const empty = {sheets: {}, sheetOrder: []} as unknown as IWorkbookData;
  await draftStore("rows", empty);
  expect(await draftStore("rows")).toEqual(empty);
  await draftStore("rows", null);
  expect(await draftStore("rows")).toBeUndefined();
});
it("rolls back earlier block writes on a later clone failure", async () => {
  const original = fixture();
  await draftStore("abort", original);
  const broken = fixture();
  broken.sheets.s!.cellData![0][0] = {v: 99};
  Object.assign(broken.sheets.s!.cellData![200], {bad: () => 0});
  await expect(draftStore("abort", broken)).rejects.toThrow();
  expect(await draftStore("abort")).toEqual(original);
});
it("reads v1 drafts and migrates on first write", async () => {
  const original = fixture(10);
  await new Promise<void>((resolve, reject) => {
    const request = indexedDB.open("prism-excel", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("drafts").put(original, "legacy");
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      request.result.close();
      resolve();
    };
  });
  expect(await draftStore("legacy")).toEqual(original);
  await draftStore("legacy", fixture(5));
  expect(await draftStore("legacy")).toEqual(fixture(5));
});
