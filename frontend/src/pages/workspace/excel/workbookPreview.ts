import {readSheet, sharedStrings} from "./sheetReader";
import {strFromU8, unzipSync} from "fflate";

export function workbookPreview(bytes: Uint8Array) {
  let remaining = 12 * 1024 * 1024;
  if (bytes.length > remaining) throw new Error();
  const paths = new Set<string>();
  let archiveSize = 0;
  let readOnly = false;
  const files = unzipSync(bytes, {
    filter(entry) {
      archiveSize += entry.originalSize;
      if (
        archiveSize > 24 * 1024 * 1024 ||
        entry.name.startsWith("_xmlsignatures/") ||
        entry.name.split("/").includes("..")
      )
        readOnly = true;
      if (
        !/^xl\/(workbook\.xml|_rels\/workbook\.xml\.rels|sharedStrings\.xml|worksheets\/[^/]+\.xml)$/.test(
          entry.name,
        )
      )
        return false;
      remaining -= entry.originalSize;
      if (remaining < 0) throw new Error();
      if (entry.name.startsWith("xl/worksheets/")) {
        paths.add(entry.name);
        return false;
      }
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
  const shared = files["xl/sharedStrings.xml"] ? sharedStrings(strFromU8(files["xl/sharedStrings.xml"])) : [];
  const cache = new Map<string, ReturnType<typeof readSheet>>();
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
    if (!paths.has(path)) return [];
    return [
      {
        path,
        name: sheet.getAttribute("name") ?? path,
        read() {
          const cached = cache.get(path);
          if (cached) {
            cache.delete(path);
            cache.set(path, cached);
            return cached;
          }
          const entry = unzipSync(bytes, {filter: (item) => item.name === path})[path];
          const grid = readSheet(strFromU8(entry), shared, readOnly);
          if (cache.size >= 2) cache.delete(cache.keys().next().value ?? "");
          cache.set(path, grid);
          return grid;
        },
      },
    ];
  });
  if (!sheets.length) throw new Error();
  return sheets;
}
