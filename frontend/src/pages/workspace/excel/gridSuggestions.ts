import type {Engine} from "./gridEngine";
import {columnLabel} from "./sheetCoordinates";

type Value = string | number | boolean | null;
type Entry = {address: string; value: Value; formula?: string; locked: boolean};
export type Context = {sheet: string; id: string; range: string; cells: Entry[]};
export type Suggestion = {cell: Entry; value: Value};

export function selectionContext(book: Engine["book"]): Context {
  const range = book.getActiveRange();
  if (!range || range.getHeight() * range.getWidth() > 100 || range.isPartOfMerge()) throw Error();
  const cells: Entry[] = [];
  range.getCellDatas().forEach((row, i) => {
    row.forEach((cell, j) => {
      const address = columnLabel(range.getColumn() + j) + (range.getRow() + i + 1);
      cells.push({
        address,
        value: cell?.p?.body?.dataStream ?? cell?.v ?? null,
        formula: cell?.f ?? undefined,
        locked: !!(cell?.f || cell?.si || cell?.p || cell?.t === 4),
      });
    });
  });
  if (!cells.length || JSON.stringify(cells).length > 12000) throw Error();
  return {sheet: range.getSheetName(), id: range.getSheetId(), range: range.getA1Notation(), cells};
}

export function suggestions(raw: string, context: Context) {
  const changes: Suggestion[] = [];
  const seen = new Set<string>();
  let response: unknown;
  try {
    response = JSON.parse(raw.trim().replace(/^```(?:json)?\s*|\s*```$/gi, ""));
  } catch {
    return {answer: raw, changes};
  }
  if (
    !response ||
    typeof response !== "object" ||
    !("answer" in response) ||
    typeof response.answer !== "string"
  )
    return {answer: raw, changes};
  if ("changes" in response && Array.isArray(response.changes)) {
    for (const item of response.changes.slice(0, 100)) {
      const cell = context.cells.find((c) => c.address === item?.address);
      const value = item?.value;
      if (!cell || cell.locked || seen.has(cell.address) || cell.value === value) continue;
      if (typeof value === "string") {
        if (value.length > 2000 || /^\s*[=+@-]/.test(value)) continue;
      } else if (value !== null && typeof value !== "boolean" && !Number.isFinite(value)) continue;
      changes.push({cell, value});
      seen.add(cell.address);
    }
  }
  return {answer: response.answer, changes};
}

function checkedEdit(book: Engine["book"], context: Context, change: Suggestion) {
  const sheet = book.getSheetBySheetId(context.id);
  if (!sheet || sheet.getSheetName() !== context.sheet || book.getActiveSheet().getSheetId() !== context.id)
    throw Error();
  const target = sheet.getRange(change.cell.address);
  const before = target.getCellData();
  if (
    target.isPartOfMerge() ||
    before?.f ||
    before?.si ||
    before?.p ||
    before?.t === 4 ||
    (before?.v ?? null) !== change.cell.value
  )
    throw Error();
  const v = change.value;
  return {
    target,
    value: {
      v,
      t:
        typeof v === "string"
          ? (1 as const)
          : typeof v === "boolean"
            ? (3 as const)
            : v === null
              ? null
              : (2 as const),
      f: null,
      p: null,
    },
  };
}
export function acceptSuggestion(book: Engine["book"], context: Context, change: Suggestion) {
  const {target, value} = checkedEdit(book, context, change);
  target.setValue(value);
}
export function acceptBatch(book: Engine["book"], context: Context, changes: Suggestion[]) {
  if (!changes.length) return;
  const edits: Record<number, Record<number, ReturnType<typeof checkedEdit>["value"]>> = {};
  for (const change of changes) {
    if (!context.cells.includes(change.cell) || change.cell.locked) throw Error();
    const {target, value} = checkedEdit(book, context, change);
    const row = target.getRow();
    edits[row] ??= {};
    edits[row][target.getColumn()] = value;
  }
  book.getActiveSheet().getRange(context.range).setValues(edits);
}
