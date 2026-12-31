import {columnLabel, coordinate} from "./sheetCoordinates";
import type {CellChange} from "./workbookEdit";
import type {workbookPreview} from "./workbookPreview";

type Sheet = ReturnType<ReturnType<typeof workbookPreview>[number]["read"]>;
export const pasteLimit = 500;

// Excel's tab-separated clipboard quotes fields containing tabs or newlines.
function parseTable(text: string) {
  if (!text || text.length > 1000000) throw new Error();
  const rows: string[][] = [];
  let row: string[] = [],
    field = "",
    quoted = false,
    count = 0;
  const input = text.replace(/\r\n?/g, "\n").replace(/\n$/, "");
  for (let i = 0; i <= input.length; i++) {
    const c = input[i];
    if (quoted) {
      if (c === '"') {
        if (input[i + 1] === '"') {
          field += '"';
          i++;
        } else quoted = false;
      } else if (c === undefined) throw new Error();
      else field += c;
    } else if (c === '"' && !field) quoted = true;
    else if (c === "\t" || c === "\n" || c === undefined) {
      if (++count > pasteLimit || field.length > 32767) throw new Error();
      row.push(field);
      field = "";
      if (c !== "\t") {
        rows.push(row);
        row = [];
      }
    } else field += c;
  }
  if (rows.some((r) => r.length !== rows[0].length)) throw new Error();
  return rows;
}

export function pasteChanges(
  text: string,
  grid: Sheet,
  path: string,
  start: string,
  existing: Map<string, CellChange>,
) {
  const origin = coordinate(start);
  const rows = parseTable(text);
  const offset = grid.values.findIndex((row) => Number(row.number) === origin.row);
  if (offset < 0 || origin.col + rows[0].length > grid.width) throw new Error();
  return rows.flatMap((fields, y) => {
    const row = grid.values[offset + y];
    if (!row || row.locked || Number(row.number) !== origin.row + y) throw new Error();
    return fields.map((value, x) => {
      const col = origin.col + x;
      if (row.formats[col] === "locked") throw new Error();
      const address = columnLabel(col) + row.number;
      const asText =
        existing.get(address)?.numeric === false || (!existing.has(address) && row.formats[col] === "text");
      const numeric =
        !asText && /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value) && value.replace(/\D/g, "").length <= 15;
      return {address, value, numeric, path};
    });
  });
}
export function copyRange(
  grid: Sheet,
  area: {left: number; right: number; top: number; bottom: number},
  changes: Map<string, CellChange>,
) {
  const {left, right, top, bottom} = area;
  if ((bottom - top + 1) * (right - left + 1) > 10000) throw new Error();
  const rows = new Map(grid.values.map((row) => [Number(row.number), row]));
  return Array.from({length: bottom - top + 1}, (_, offset) => {
    const n = top + offset;
    const row = rows.get(n);
    return Array.from({length: right - left + 1}, (_, x) => {
      const col = left + x;
      const value = changes.get(columnLabel(col) + n)?.value ?? row?.cells[col] ?? "";
      return /[\t\r\n"]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value;
    }).join("\t");
  }).join("\n");
}
