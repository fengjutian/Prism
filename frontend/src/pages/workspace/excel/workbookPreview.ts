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
        name: sheet.getAttribute("name") ?? path,
        read() {
          const rows = Array.from(xml(path).querySelectorAll("sheetData > row")).slice(0, 30);
          let width = 1;
          const values = rows.map((row, index) => {
            const cells: string[] = [];
            for (const cell of row.querySelectorAll("c")) {
              const ref = cell.getAttribute("r")?.match(/^[A-Z]+/)?.[0];
              const col = ref?.length === 1 ? ref.charCodeAt(0) - 65 : ref ? 16 : cells.length;
              if (col >= 16) continue;
              width = Math.max(width, col + 1);
              const type = cell.getAttribute("t");
              const value = cell.querySelector("v")?.textContent ?? "";
              const formula = cell.querySelector("f")?.textContent;
              cells[col] = formula
                ? `=${formula}`
                : type === "s"
                  ? (shared[Number(value)] ?? "")
                  : type === "inlineStr"
                    ? (cell.querySelector("is")?.textContent ?? "")
                    : value;
            }
            return {number: row.getAttribute("r") ?? String(index + 1), cells};
          });
          return {values, width};
        },
      },
    ];
  });
  if (!sheets.length) throw new Error();
  return sheets;
}
