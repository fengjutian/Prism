import {expect, it, vi} from "vitest";
import type {Engine} from "./gridEngine";
import {selectionContext, acceptSuggestion, suggestions} from "./gridSuggestions";
function setup() {
  const target = {getCellData: () => ({v: 10}), isPartOfMerge: () => false, setValue: vi.fn()};
  const sheet = {getSheetId: () => "s", getSheetName: () => "Orders", getRange: () => target};
  const range = {
    ...sheet,
    getHeight: () => 1,
    getWidth: () => 2,
    getColumn: () => 25,
    getRow: () => 2,
    isPartOfMerge: () => false,
    getCellDatas: () => [[{v: 10}, {v: 20, f: "=Z3*2"}]],
    getA1Notation: () => "Z3:AA3",
  };
  const book = {
    getActiveRange: () => range,
    getSheetBySheetId: () => sheet,
    getActiveSheet: () => sheet,
  } as unknown as Engine["book"];
  return {book, target, range};
}
it("limits selection and excludes out-of-range, formula and repeated changes", () => {
  const {book, range} = setup();
  const context = selectionContext(book);
  expect(context.cells.map((cell) => cell.address)).toEqual(["Z3", "AA3"]);
  const changes = [
    {address: "A1", value: 1},
    {address: "AA3", value: 1},
    {address: "Z3", value: "=A1"},
    {address: "Z3", value: 0},
    {address: "Z3", value: 30},
  ];
  const result = suggestions(JSON.stringify({answer: "ok", changes}), context);
  expect(result.changes).toEqual([{cell: context.cells[0], value: 0}]);
  range.getWidth = () => 101;
  expect(() => selectionContext(book)).toThrow();
});
it("requires explicit application and refuses stale cells", () => {
  const {book, target} = setup();
  const context = selectionContext(book);
  const change = {cell: context.cells[0], value: 12};
  expect(target.setValue).not.toHaveBeenCalled();
  target.getCellData = () => ({v: 42});
  expect(() => acceptSuggestion(book, context, change)).toThrow();
  expect(target.setValue).not.toHaveBeenCalled();
  target.getCellData = () => ({v: 10});
  acceptSuggestion(book, context, change);
  expect(target.setValue).toHaveBeenCalledWith(expect.objectContaining({v: 12, f: null}));
});
it("keeps unstructured replies read only", () => {
  expect(suggestions("=SUM(A1:A2)", selectionContext(setup().book))).toEqual({
    answer: "=SUM(A1:A2)",
    changes: [],
  });
});
