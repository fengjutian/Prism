import {coordinate, columnIndex} from "./sheetCoordinates";
import {strFromU8, strToU8, unzipSync, zipSync} from "fflate";

export type CellChange = {path: string; address: string; value: string; numeric: boolean};

export function editableCell(cell: Element) {
  return (
    !cell.querySelector("f, r, extLst") &&
    !cell.hasAttribute("cm") &&
    !cell.hasAttribute("vm") &&
    ["n", "s", "inlineStr"].includes(cell.getAttribute("t") ?? "n")
  );
}

export function validateChange({numeric, value}: CellChange) {
  if (value.length > 32767) throw new Error();
  if (numeric && value) {
    if (!/^-?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?$/.test(value) || !Number.isFinite(Number(value)))
      throw new Error();
  }
}

export function editWorkbook(bytes: Uint8Array, changes: CellChange[]) {
  let budget = 24 * 1024 * 1024;
  const files = unzipSync(bytes, {
    filter(entry) {
      budget -= entry.originalSize;
      if (budget < 0 || entry.name.startsWith("_xmlsignatures/") || entry.name.split("/").includes(".."))
        throw new Error();
      return true;
    },
  });
  const documents = new Map<string, Document>();
  function load(path: string) {
    const existing = documents.get(path);
    if (existing) return existing;
    const text = strFromU8(files[path]);
    if (text.includes("<!DOCTYPE")) throw new Error();
    const doc = new DOMParser().parseFromString(text, "application/xml");
    if (doc.querySelector("parsererror")) throw new Error();
    documents.set(path, doc);
    return doc;
  }
  const rowMaps = new Map<string, Map<string | null, Element>>();
  for (const change of changes) {
    validateChange(change);
    const {path, address, value, numeric} = change;
    if (!/^xl\/worksheets\/[^/]+\.xml$/.test(path)) throw new Error();
    const pos = coordinate(address);
    const doc = load(path);
    let rows = rowMaps.get(path);
    if (!rows) {
      if (doc.querySelector("sheetProtection,mergeCells,f[t='array'],f[t='dataTable']")) throw new Error();
      rows = new Map(Array.from(doc.querySelectorAll("sheetData > row"), (r) => [r.getAttribute("r"), r]));
      rowMaps.set(path, rows);
    }
    const row = rows.get(String(pos.row));
    if (!row) throw new Error();
    let cell = row.querySelector(`c[r="${address}"]`);
    if (!cell) {
      cell = doc.createElementNS(row.namespaceURI, "c");
      cell.setAttribute("r", address);
      const next = Array.from(row.children).find((other) => {
        const col = other.getAttribute("r")?.match(/^[A-Z]+/)?.[0];
        return !col || columnIndex(col) > pos.col;
      });
      row.insertBefore(cell, next ?? null);
    }
    if (!editableCell(cell)) throw new Error();
    cell.replaceChildren();
    cell.removeAttribute("t");
    if (!value) continue;
    if (numeric) {
      const v = doc.createElementNS(cell.namespaceURI, "v");
      v.textContent = value;
      cell.append(v);
    } else {
      cell.setAttribute("t", "inlineStr");
      const inline = doc.createElementNS(cell.namespaceURI, "is");
      const text = doc.createElementNS(cell.namespaceURI, "t");
      text.setAttributeNS("http://www.w3.org/XML/1998/namespace", "xml:space", "preserve");
      text.textContent = value.replace(/_x[0-9a-f]{4}_/gi, (match) => `_x005F_${match.slice(1)}`);
      inline.append(text);
      cell.append(inline);
    }
  }
  const workbook = load("xl/workbook.xml");
  const calc =
    workbook.querySelector("calcPr") ??
    workbook.createElementNS(workbook.documentElement.namespaceURI, "calcPr");
  if (!calc.parentNode)
    workbook.documentElement.insertBefore(
      calc,
      workbook.querySelector(
        "oleSize,customWorkbookViews,pivotCaches,smartTagPr,smartTagTypes,webPublishing,fileRecoveryPr,webPublishObjects,extLst",
      ),
    );
  calc.setAttribute("fullCalcOnLoad", "1");
  calc.setAttribute("forceFullCalc", "1");
  for (const [path, doc] of documents)
    files[path] = new Uint8Array(strToU8(new XMLSerializer().serializeToString(doc)));
  return new Uint8Array(zipSync(files, {level: 1}));
}
