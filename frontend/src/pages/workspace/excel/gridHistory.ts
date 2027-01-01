import type {IWorkbookData, ICellData} from "@univerjs/presets";
import {columnLabel} from "./sheetCoordinates";

// Snapshots are plain workbook data. Keep equal rows without serializing the whole workbook.
function equal(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b))
    return false;
  const left = a as Record<string, unknown>,
    right = b as Record<string, unknown>;
  if (Array.isArray(a) && Array.isArray(b) && a.length !== b.length) return false;
  const keys = Object.keys(left);
  if (keys.length !== Object.keys(right).length) return false;
  for (const key of keys) if (!Object.hasOwn(right, key) || !equal(left[key], right[key])) return false;
  return true;
}
export function shareRows(previous: IWorkbookData | undefined, next: IWorkbookData) {
  if (!previous) return next;
  const sheets = {...next.sheets};
  for (const id of next.sheetOrder) {
    const sheet = sheets[id],
      before = previous.sheets[id]?.cellData;
    if (!before || !sheet?.cellData) continue;
    const cellData = {...sheet.cellData};
    for (const r of Object.keys(cellData)) {
      if (equal(before[+r], cellData[+r])) cellData[+r] = before[+r];
    }
    sheets[id] = {...sheet, cellData};
  }
  const result = {...next, sheets};
  return equal(previous, result) ? previous : result;
}
function display(cell: ICellData | undefined | null) {
  return cell?.f ?? cell?.p?.body?.dataStream ?? cell?.v ?? null;
}
export function cellDifferences(before: IWorkbookData, after: IWorkbookData) {
  const lines: string[] = [];
  let count = 0;
  for (const id of new Set([...before.sheetOrder, ...after.sheetOrder])) {
    const a = before.sheets[id],
      b = after.sheets[id];
    const left = a?.cellData ?? {},
      right = b?.cellData ?? {};
    for (const row of new Set([...Object.keys(left), ...Object.keys(right)])) {
      const x = left[+row],
        y = right[+row];
      if (x === y) continue;
      for (const col of new Set([...Object.keys(x ?? {}), ...Object.keys(y ?? {})])) {
        const oldValue = display(x?.[+col]),
          newValue = display(y?.[+col]);
        if (oldValue === newValue) continue;
        count++;
        if (lines.length < 20)
          lines.push(
            `${b?.name ?? a?.name}!${columnLabel(+col)}${+row + 1}  ${JSON.stringify(oldValue)} → ${JSON.stringify(newValue)}`,
          );
      }
    }
  }
  return {count, lines};
}

export function snapshotTimer(capture: () => void) {
  let idle: ReturnType<typeof setTimeout> | undefined;
  let deadline: ReturnType<typeof setTimeout> | undefined;
  function stop() {
    clearTimeout(idle);
    clearTimeout(deadline);
    idle = deadline = undefined;
  }
  function flush() {
    stop();
    capture();
  }
  return {
    stop,
    flush,
    request() {
      clearTimeout(idle);
      idle = setTimeout(flush, 1800);
      deadline ??= setTimeout(flush, 15000);
    },
  };
}
