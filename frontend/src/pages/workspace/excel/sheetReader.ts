import {SaxesParser} from "saxes";
import {columnIndex, columnLabel, rowCount} from "./sheetCoordinates";

type Row = {
  number: string;
  index: number;
  locked: boolean;
  cells: string[];
  formats: ("number" | "text" | "locked")[];
  kinds: ("formula" | "numeric" | "text" | "error" | "boolean")[];
};

function parser() {
  const reader = new SaxesParser<{xmlns: false; position: false}>({xmlns: false, position: false});
  reader.on("doctype", () => {
    throw new Error();
  });
  return reader;
}
function local(name: string) {
  const colon = name.indexOf(":");
  return colon === -1 ? name : name.slice(colon + 1);
}

export function sharedStrings(xml: string) {
  const strings: string[] = [];
  const reader = parser();
  let item = "",
    text = false,
    phonetic = false;
  reader.on("opentag", (tag) => {
    const name = local(tag.name);
    if (name === "si") item = "";
    if (name === "rPh") phonetic = true;
    if (name === "t") text = !phonetic;
  });
  const append = (s: string) => {
    if (text) item += s;
  };
  reader.on("text", append);
  reader.on("cdata", append);
  reader.on("closetag", (tag) => {
    const name = local(tag.name);
    if (name === "t") text = false;
    if (name === "rPh") phonetic = false;
    if (name === "si") strings.push(item);
  });
  reader.write(xml).close();
  return strings;
}

// Build the indexed view directly from XML events. The original archive stays untouched.
export function readSheet(xml: string, shared: string[], readOnly: boolean) {
  const reader = parser();
  const values: Row[] = [];
  const byRow = new Map<number, Row>();
  let width = 1,
    locked = readOnly;
  let row: Row | undefined;
  let inData = false,
    inCell = false,
    protectedCell = false;
  let col = 0,
    type = "",
    value = "",
    formula: string | undefined;
  let field = "",
    phonetic = false;
  reader.on("opentag", (tag) => {
    const name = local(tag.name);
    const attrs = tag.attributes;
    if (name === "sheetProtection" || name === "mergeCells") locked = true;
    if (name === "sheetData") {
      inData = true;
      return;
    }
    if (!inData) return;
    if (name === "row") {
      const number = attrs.r ?? String(values.length + 1);
      if (!/^[1-9]\d{0,6}$/.test(number) || Number(number) > rowCount) throw new Error();
      row = {number, index: values.length, locked: !attrs.r, cells: [], formats: [], kinds: []};
      values.push(row);
      byRow.set(Number(number), row);
      return;
    }
    if (!row) return;
    if (name === "c") {
      const ref = attrs.r?.match(/^[A-Z]+/)?.[0];
      col = ref ? columnIndex(ref) : row.cells.length;
      width = Math.max(width, col + 1);
      type = attrs.t ?? "n";
      protectedCell =
        attrs.r !== columnLabel(col) + row.number || attrs.cm !== undefined || attrs.vm !== undefined;
      value = "";
      formula = undefined;
      field = "";
      inCell = true;
      return;
    }
    if (!inCell) return;
    if (name === "f") {
      if (attrs.t === "array" || attrs.t === "dataTable") locked = true;
      formula = "";
      field = "f";
      protectedCell = true;
    } else if (name === "r" || name === "extLst") protectedCell = true;
    else if (name === "rPh") phonetic = true;
    else if (name === "v" || (name === "t" && type === "inlineStr" && !phonetic)) field = name;
  });
  const append = (s: string) => {
    if (field === "f") formula += s;
    else if (field) value += s;
  };
  reader.on("text", append);
  reader.on("cdata", append);
  reader.on("closetag", (tag) => {
    const name = local(tag.name);
    if (name === "sheetData") inData = false;
    if (name === "row") row = undefined;
    if (!inCell || !row) return;
    if (name === field) field = "";
    if (name === "rPh") phonetic = false;
    if (name !== "c") return;
    inCell = false;
    row.formats[col] = protectedCell
      ? "locked"
      : type === "n"
        ? "number"
        : type === "s" || type === "inlineStr"
          ? "text"
          : "locked";
    row.kinds[col] =
      formula !== undefined
        ? "formula"
        : type === "e"
          ? "error"
          : type === "b"
            ? "boolean"
            : type === "n"
              ? "numeric"
              : "text";
    row.cells[col] =
      formula !== undefined ? `=${formula}` : type === "s" ? (shared[Number(value)] ?? "") : value;
  });
  reader.write(xml).close();
  if (locked) for (const item of values) item.locked = true;
  return {values, width, locked, byRow};
}
