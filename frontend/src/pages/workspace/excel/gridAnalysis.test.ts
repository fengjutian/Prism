// @vitest-environment node
import {it, expect} from "vitest";
import ExcelJS from "exceljs";
import {analyzeGrid, type Matrix} from "./gridAnalysis";
import {gridFile, openGrid} from "./gridIO";
import {combineBooks} from "./gridBatch";
import type {IWorkbookData} from "@univerjs/presets";

const rows: Matrix = [
  ["key", "value"],
  ["a", 1],
  ["a", 2],
  ["b", 3],
];
it("summarizes, cleans, masks and fills without changing the source", () => {
  expect(analyzeGrid(rows, "pivot", 0, 1).slice(1)).toEqual([
    ["a", 3],
    ["b", 3],
  ]);
  expect(analyzeGrid(rows, "pivot", 0, 1, [], "avg")[1][1]).toBe(1.5);
  expect(analyzeGrid(rows, "quality", 0, 1)[1][2]).toBe(1);
  expect(analyzeGrid(rows, "unique", 0, 1)).toHaveLength(3);
  expect(analyzeGrid(rows, "mask", 0, 1)[1][0]).toBe("***");
  expect(analyzeGrid([...rows, [null, " x "]], "fill", 0, 1)[4][0]).toBe("b");
  expect(analyzeGrid([...rows, [null, " x "]], "trim", 0, 1)[4][1]).toBe("x");
  expect(rows[1][0]).toBe("a");
});
it("calculates linear trend, outliers and correlation", () => {
  expect(analyzeGrid(rows, "forecast", 0, 1).slice(1)).toEqual([
    [4, 4],
    [5, 5],
    [6, 6],
  ]);
  expect(analyzeGrid(rows, "correlation", 1, 1)[0][1]).toBe(1);
  expect(analyzeGrid([...rows, ["c", 1], ["d", 2], ["e", 200]], "anomaly", 0, 1)[1][0]).toBe("e");
  expect(() => analyzeGrid(rows, "correlation", 0, 1)).toThrow();
});
it("flags duplicate keys, missing entries and changed cells", () => {
  expect(() => analyzeGrid(rows, "reconcile", 0, 1, rows)).toThrow();
  const a = rows.slice(0, 2),
    b = [rows[0], rows[3]];
  expect(analyzeGrid(a, "reconcile", 0, 1, b).slice(1)).toEqual([
    ["a", 1, null, 1],
    ["b", null, 3, -3],
  ]);
  expect(analyzeGrid(a, "diff", 0, 1, b)).toHaveLength(3);
});
async function fixture(title = "key") {
  const book = new ExcelJS.Workbook();
  const sheet = book.addWorksheet("Orders");
  sheet.addRows([
    [title, "total"],
    ["=A1", {formula: "SUM(1,2)", result: 3}],
  ]);
  sheet.getCell("A1").font = {bold: true};
  sheet.getColumn(2).width = 18;
  return new File([await book.xlsx.writeBuffer()], "orders.xlsx");
}
it("round trips formulas, literal text and styles", async () => {
  const src = await openGrid(await fixture());
  const file = await gridFile({...src, styles: {}} as IWorkbookData);
  const out = new ExcelJS.Workbook();
  await out.xlsx.load(await file.arrayBuffer());
  const sheet = out.worksheets[0];
  expect(sheet.getCell("A2").value).toBe("=A1");
  expect(sheet.getCell("B2").formula).toBe("SUM(1,2)");
  expect(sheet.getCell("A1").font.bold).toBe(true);
  expect(sheet.getColumn(2).width).toBe(18);
});
it("checks headers before combining cached values", async () => {
  const input = await fixture();
  expect(await combineBooks([input, input])).toEqual([
    ["key", "total"],
    ["=A1", 3],
    ["=A1", 3],
  ]);
  await expect(combineBooks([input, await fixture("other")])).rejects.toThrow();
});
