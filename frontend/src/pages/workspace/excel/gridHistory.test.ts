import {it, expect, vi, afterEach} from "vitest";
import type {IWorkbookData} from "@univerjs/presets";
import {shareRows, cellDifferences, snapshotTimer} from "./gridHistory";
function book() {
  return {
    sheetOrder: ["s"],
    sheets: {s: {name: "Orders", cellData: {0: {0: {v: 0}}, 1: {26: {f: "=SUM(A1:A2)", v: 0}}}}},
  } as unknown as IWorkbookData;
}
afterEach(() => {
  vi.useRealTimers();
});
it("skips identical snapshots and shares only untouched rows", () => {
  const old = book();
  expect(shareRows(old, book())).toBe(old);
  const next = book();
  const cells = next.sheets.s!.cellData!;
  cells[0][0] = {v: 12};
  const shared = shareRows(old, next);
  expect(shared.sheets.s?.cellData?.[1]).toBe(old.sheets.s?.cellData?.[1]);
  expect(shared.sheets.s?.cellData?.[0]).not.toBe(old.sheets.s?.cellData?.[0]);
  expect(cellDifferences(old, shared)).toEqual({count: 1, lines: ["Orders!A1  0 → 12"]});
  expect(cellDifferences(shared, old).lines).toEqual(["Orders!A1  12 → 0"]);
});
it("captures changed formulas and caps displayed differences", () => {
  const next = book();
  next.sheets.s!.cellData![1][26] = {f: "=A1"};
  expect(cellDifferences(book(), next).lines).toEqual(['Orders!AA2  "=SUM(A1:A2)" → "=A1"']);
  for (let i = 2; i < 32; i++) next.sheets.s!.cellData![i] = {0: {v: false}};
  const result = cellDifferences(book(), next);
  expect(result.count).toBe(31);
  expect(result.lines).toHaveLength(20);
});
it("bounds continuous typing, flushes pending edits once and cancels on disposal", () => {
  vi.useFakeTimers();
  const fn = vi.fn();
  const timer = snapshotTimer(fn);
  for (let i = 0; i < 15; i++) {
    timer.request();
    vi.advanceTimersByTime(1000);
  }
  expect(fn).toHaveBeenCalledTimes(1);
  timer.request();
  vi.advanceTimersByTime(1800);
  expect(fn).toHaveBeenCalledTimes(2);
  timer.request();
  timer.flush();
  timer.request();
  timer.stop();
  vi.runAllTimers();
  expect(fn).toHaveBeenCalledTimes(3);
});
