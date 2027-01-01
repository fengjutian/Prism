import {it, expect, vi} from "vitest";
import type {Engine} from "./gridEngine";
import type {Matrix} from "./gridAnalysis";
import {crossTable, formulaIssue, repairFormula} from "./gridMetrics";
const rows: Matrix = [
  ["region", "item", "sales"],
  ["East", "A", 10],
  ["East", "B", 0],
  ["West", "B", 20],
  ["West", "B", 30],
  ["West", "A", null],
];
const options = {row: 0, column: 1, value: 2, filter: 0, match: "", operation: "sum"};
it("links the dashboard and pivot while distinguishing blanks and zero", () => {
  const result = crossTable(rows, options, "Total");
  expect(result.table).toEqual([
    ["region", "A", "B", "Total"],
    ["East", 10, 0, 10],
    ["West", null, 50, 50],
    ["Total", 10, 50, 60],
  ]);
  expect(result.chart).toEqual([
    ["region", "sales"],
    ["East", 10],
    ["West", 50],
  ]);
  expect(result.count).toBe(4);
  expect(crossTable(rows, {...options, match: "east"}, "Total").total).toBe(10);
});
it("recomputes weighted totals and handles missing matches", () => {
  const data = crossTable(rows, {...options, operation: "avg"}, "Total");
  expect(data.table.at(-1)).toEqual(["Total", 10, 50 / 3, 15]);
  expect(crossTable(rows, {...options, match: "none"}, "Total").total).toBeNull();
  expect(crossTable(rows, {...options, column: -1, operation: "count"}, "Total").total).toBe(4);
});
it("rejects oversized cross products before materializing them", () => {
  const big = Array.from({length: 500}, (_, i) => [i, i % 150, 1]);
  expect(() => crossTable([rows[0], ...big], options, "Total")).toThrow();
});
it("only offers repairs for recognized literal range typos", () => {
  expect(formulaIssue("=SUMM($B$2:B8)", "#NAME?")?.repair).toBe("=SUM($B$2:B8)");
  expect(formulaIssue("=SUMM(B2)+C2", "#NAME?")?.repair).toBeUndefined();
  expect(formulaIssue("=1/0", "#DIV/0!")).toEqual({error: "#DIV/0!"});
  expect(formulaIssue('=IF(A1,"#REF!",0)', 0)).toBeUndefined();
});
it("refuses stale repairs", () => {
  const setFormula = vi.fn();
  const sheet = {
    getSheetId: () => "s",
    getSheetName: () => "Data",
    getRange: () => ({getFormula: () => "=MAX(B2)", isPartOfMerge: () => false, setFormula}),
  };
  const book = {getActiveSheet: () => sheet} as unknown as Engine["book"];
  expect(() =>
    repairFormula(
      book,
      {id: "s", name: "Data", address: "A1"},
      {address: "A1", formula: "=SUMM(B2)", repair: "=SUM(B2)"},
    ),
  ).toThrow();
  expect(setFormula).not.toHaveBeenCalled();
});
