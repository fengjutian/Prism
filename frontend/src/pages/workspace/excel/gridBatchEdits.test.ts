import {expect, it, vi} from "vitest";
import {acceptBatch, type Context} from "./gridSuggestions";
import type {Engine} from "./gridEngine";
import {calculatePreview} from "./gridPreview";
import {processWorkbook, type AnalysisJob} from "./gridJobs";

const job: AnalysisJob = {
  kind: "analysis",
  language: "en",
  mode: "pivot",
  aggregate: "sum",
  key: 0,
  value: 1,
  rows: [
    ["a", "b"],
    ["x", 10],
    ["x", 12],
  ],
  other: [],
};
it("keeps grouping and local commands consistent across preview paths", () => {
  expect(calculatePreview(job).output[1]).toEqual(["x", 22]);
  expect(calculatePreview({...job, command: "deduplicate column 1"}).output).toHaveLength(2);
});
it("does not start an analysis after cancellation", async () => {
  const controller = new AbortController();
  controller.abort();
  await expect(processWorkbook(job, controller.signal)).rejects.toMatchObject({name: "AbortError"});
});
it("validates the entire batch before issuing a single sparse edit", () => {
  const ctx: Context = {
    sheet: "Data",
    id: "s",
    range: "B3:D3",
    cells: [
      {address: "B3", value: 1, locked: false},
      {address: "D3", value: 2, locked: false},
    ],
  };
  const edits = ctx.cells.map((cell) => ({cell, value: 3}));
  const setValues = vi.fn();
  let last = 9;
  const sheet = {
    getSheetId: () => "s",
    getSheetName: () => "Data",
    getRange: (address: string) => ({
      getRow: () => 2,
      getColumn: () => (address === "B3" ? 1 : 3),
      isPartOfMerge: () => false,
      getCellData: () => ({v: address === "B3" ? 1 : last}),
      setValues,
    }),
  };
  const book = {getActiveSheet: () => sheet, getSheetBySheetId: () => sheet} as unknown as Engine["book"];
  expect(() => acceptBatch(book, ctx, edits)).toThrow();
  expect(setValues).not.toHaveBeenCalled();
  last = 2;
  acceptBatch(book, ctx, edits);
  expect(setValues).toHaveBeenCalledTimes(1);
  expect(Object.keys(setValues.mock.calls[0][0][2])).toEqual(["1", "3"]);
});
