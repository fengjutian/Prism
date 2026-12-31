import {columnLabel, columnIndex} from "./sheetCoordinates";
import {editableCell} from "./workbookEdit";
import {strFromU8, unzipSync} from "fflate";

export function workbookPreview(bytes: Uint8Array) {
  let remaining = 12 * 1024 * 1024;
  if (bytes.length > remaining) throw new Error();
  const files = unzipSync(bytes, {
    filter(entry) {
      if (
        !/^xl\/(workbook\.xml|_rels\/workbook\.xml\.rels|sharedStrings\.xml|worksheets\/[^/]+\.xml)$/.test(
          entry.name,
        )
      )
        return false;
      remaining -= entry.originalSize;
      if (remaining < 0) throw new Error();
      return true;
    },
  });
  function xml(path: string) {
    const data = strFromU8(files[path]);
    if (data.includes("<!DOCTYPE")) throw new Error();
    const doc = new DOMParser().parseFromString(data, "application/xml");
    if (doc.querySelector("parsererror")) throw new Error();
    return doc;
  }
  const shared = files["xl/sharedStrings.xml"]
    ? Array.from(xml("xl/sharedStrings.xml").querySelectorAll("si"), (node) => node.textContent)
    : [];
  const targets = new Map(
    Array.from(xml("xl/_rels/workbook.xml.rels").querySelectorAll("Relationship"), (rel) => [
      rel.getAttribute("Id"),
      rel.getAttribute("Target"),
    ]),
  );
  const sheets = Array.from(xml("xl/workbook.xml").querySelectorAll("sheet")).flatMap((sheet) => {
    if ((sheet.getAttribute("state") ?? "visible") !== "visible") return [];
    const target = targets.get(sheet.getAttribute("r:id"));
    if (!target) return [];
    const path = target.startsWith("/") ? target.slice(1) : `xl/${target}`;
    if (!files[path]) return [];
    return [
      {
        path,
        name: sheet.getAttribute("name") ?? path,
        read() {
          const doc = xml(path);
          const locked = Boolean(
            doc.querySelector("sheetProtection,mergeCells,f[t='array'],f[t='dataTable']"),
          );
          const rows = Array.from(doc.querySelectorAll("sheetData > row"));
          let width = 1;
          const values = rows.map((row, index) => {
            const number = row.getAttribute("r");
            if (number && !/^[1-9]\d{0,6}$/.test(number)) throw new Error();
            if (number && Number(number) > 1048576) throw new Error();
            let count = 0;
            for (const cell of row.children) {
              if (cell.localName !== "c") continue;
              const ref = cell.getAttribute("r")?.match(/^[A-Z]+/)?.[0];
              count = ref ? columnIndex(ref) + 1 : count + 1;
              width = Math.max(width, count);
            }
            // Resolve strings and formulas only when a page or clipboard operation reads this row.
            const parse = () => {
              const cells: string[] = [];
              const kinds: ("formula" | "numeric" | "text" | "error" | "boolean")[] = [];
              const formats: ("number" | "text" | "locked")[] = [];

              for (const cell of row.querySelectorAll("c")) {
                const ref = cell.getAttribute("r")?.match(/^[A-Z]+/)?.[0];
                const col = ref ? columnIndex(ref) : cells.length;

                const type = cell.getAttribute("t");
                formats[col] =
                  !editableCell(cell) || cell.getAttribute("r") !== columnLabel(col) + number
                    ? "locked"
                    : !type || type === "n"
                      ? "number"
                      : "text";
                const value = cell.querySelector("v")?.textContent ?? "";
                const formula = cell.querySelector("f")?.textContent;
                kinds[col] =
                  formula != null
                    ? "formula"
                    : type === "e"
                      ? "error"
                      : type === "b"
                        ? "boolean"
                        : !type || type === "n"
                          ? "numeric"
                          : "text";
                cells[col] =
                  formula != null
                    ? `=${formula}`
                    : type === "s"
                      ? (shared[Number(value)] ?? "")
                      : type === "inlineStr"
                        ? (cell.querySelector("is")?.textContent ?? "")
                        : value;
              }
              return {cells, formats, kinds};
            };
            let parsed: ReturnType<typeof parse> | undefined;
            return {
              number: number ?? String(index + 1),
              locked: locked || !number,
              get cells() {
                parsed ??= parse();
                return parsed.cells;
              },
              get kinds() {
                parsed ??= parse();
                return parsed.kinds;
              },
              get formats() {
                parsed ??= parse();
                return parsed.formats;
              },
            };
          });
          return {values, width, locked, byRow: new Map(values.map((row) => [Number(row.number), row]))};
        },
      },
    ];
  });
  if (!sheets.length) throw new Error();
  return sheets;
}
