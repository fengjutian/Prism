import ExcelJS from "exceljs";
import {unzipSync} from "fflate";
import type {IWorkbookData, IStyleData, ICellData} from "@univerjs/presets";

function color(rgb?: string) {
  return rgb ? {rgb: `#${rgb.slice(-6)}`} : undefined;
}
function excelColor(rgb: string) {
  return {argb: `FF${rgb.slice(-6)}`};
}
const edges = {t: "top", b: "bottom", l: "left", r: "right"} as const;
const sides = Object.keys(edges) as (keyof typeof edges)[];
export async function openGrid(source: File): Promise<Partial<IWorkbookData>> {
  if (source.size > 12 * 1024 * 1024) throw Error();
  const buffer = await source.arrayBuffer();
  let size = 0;
  unzipSync(new Uint8Array(buffer), {
    filter: (entry) => {
      size += entry.originalSize;
      if (size > 48 * 1024 * 1024) throw Error();
      return false;
    },
  });
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(buffer);
  const sheets: IWorkbookData["sheets"] = {};
  let count = 0;
  workbook.eachSheet((sheet, i) => {
    const id = `sheet${i}`;
    const cellData: NonNullable<IWorkbookData["sheets"][string]>["cellData"] = {};
    const columnData: Record<number, {w: number; hd: 0 | 1}> = {};
    const rowData: Record<number, {h: number; hd: 0 | 1}> = {};
    sheet.columns?.forEach((col, j) => {
      if (col.width || col.hidden) columnData[j] = {w: (col.width || 12) * 7, hd: col.hidden ? 1 : 0};
    });
    sheet.eachRow((row, r) => {
      if (row.height || row.hidden)
        rowData[r - 1] = {h: ((row.height || 15) * 4) / 3, hd: row.hidden ? 1 : 0};
      row.eachCell((cell, c) => {
        if (++count > 200000) throw Error();
        if (cell.type === ExcelJS.ValueType.Merge) return;
        const raw = cell.formula ? cell.result : cell.value;
        const v =
          raw instanceof Date
            ? raw.getTime() / 86400000 + (workbook.properties.date1904 ? 24107 : 25569)
            : raw && typeof raw === "object"
              ? cell.text
              : (raw ?? null);
        const font = cell.font;
        const s: IStyleData = {
          ff: font?.name,
          fs: font?.size,
          bl: font?.bold ? 1 : 0,
          it: font?.italic ? 1 : 0,
          cl: color(font?.color?.argb),
          bg: color(cell.fill?.type === "pattern" ? cell.fill.fgColor?.argb : undefined),
          n: cell.numFmt ? {pattern: cell.numFmt} : undefined,
          ht: ({left: 1, center: 2, right: 3} as Record<string, number>)[cell.alignment?.horizontal ?? ""],
        };
        for (const edge of sides) {
          const line = cell.border?.[edges[edge]];
          if (!line?.style) continue;
          s.bd ??= {};
          s.bd[edge] = {s: 1, cl: color(line.color?.argb) ?? {rgb: "#000000"}};
        }
        cellData[r - 1] ??= {};
        const cells = cellData[r - 1];
        cells[c - 1] = {v, f: cell.formula ? `=${cell.formula}` : undefined, s};
      });
    });
    const mergeData = (sheet.model.merges ?? []).map((range) => {
      const [a, b] = range.split(":").map((address) => sheet.getCell(address));
      return {
        startRow: Number(a.row) - 1,
        endRow: Number(b.row) - 1,
        startColumn: Number(a.col) - 1,
        endColumn: Number(b.col) - 1,
      };
    });
    sheets[id] = {
      id,
      name: sheet.name,
      rowCount: Math.max(1000, sheet.rowCount + 50),
      columnCount: Math.max(26, sheet.columnCount + 5),
      cellData,
      mergeData,
      rowData,
      columnData,
      hidden: sheet.state === "visible" ? 0 : 1,
    };
  });
  if (!Object.keys(sheets).length) throw Error();
  return {name: source.name, sheets, sheetOrder: Object.keys(sheets)};
}
export async function gridFile(data: IWorkbookData) {
  const out = new ExcelJS.Workbook();
  out.calcProperties.fullCalcOnLoad = true;
  for (const id of data.sheetOrder) {
    const src = data.sheets[id];
    if (!src) continue;
    const sheet = out.addWorksheet(src.name, {state: src.hidden ? "hidden" : "visible"});
    for (const [i, col] of Object.entries(src.columnData ?? {})) {
      if (!col) continue;
      const target = sheet.getColumn(+i + 1);
      if (col.w) target.width = col.w / 7;
      target.hidden = !!col.hd;
    }
    for (const [i, row] of Object.entries(src.rowData ?? {})) {
      if (!row) continue;
      const target = sheet.getRow(+i + 1);
      if (row.h) target.height = row.h * 0.75;
      target.hidden = !!row.hd;
    }
    for (const [r, row] of Object.entries(src.cellData ?? {})) {
      for (const [c, item] of Object.entries(row ?? {}) as [string, ICellData][]) {
        if (!item) continue;
        const cell = sheet.getCell(+r + 1, +c + 1);
        cell.value = item.f
          ? {formula: item.f.replace(/^=/, ""), result: item.v ?? undefined}
          : (item.v ?? item.p?.body?.dataStream?.trimEnd() ?? null);
        const s = typeof item.s === "string" ? data.styles[item.s] : item.s;
        if (!s) continue;
        cell.font = {
          name: s.ff ?? "Calibri",
          size: s.fs ?? 11,
          bold: !!s.bl,
          italic: !!s.it,
          underline: !!s.ul?.s,
          color: s.cl?.rgb ? excelColor(s.cl.rgb) : undefined,
        };
        if (s.bg?.rgb) cell.fill = {type: "pattern", pattern: "solid", fgColor: excelColor(s.bg.rgb)};
        if (s.n) cell.numFmt = s.n.pattern;
        if (s.ht)
          cell.alignment = {horizontal: ([undefined, "left", "center", "right"] as const)[Number(s.ht)]};
        const border: Partial<ExcelJS.Borders> = {};
        for (const edge of sides) {
          const line = s.bd?.[edge];
          if (line) border[edges[edge]] = {style: "thin", color: excelColor(line.cl?.rgb ?? "#000000")};
        }
        cell.border = border;
      }
    }
    for (const m of src.mergeData ?? [])
      sheet.mergeCells(m.startRow + 1, m.startColumn + 1, m.endRow + 1, m.endColumn + 1);
  }
  return new File([await out.xlsx.writeBuffer()], `${data.name.replace(/\.xlsx$/i, "")}.xlsx`, {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });
}
