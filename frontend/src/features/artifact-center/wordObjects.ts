const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
const A = "http://schemas.openxmlformats.org/drawingml/2006/main";
const R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing";

export type TableAction = {kind: "row" | "column"; table: number; at: number; remove: boolean};
export type ObjectAction =
  | TableAction
  | {kind: "picture"; index: number; file: Uint8Array; width: number; height: number};

function children(parent: Element, name: string) {
  return Array.from(parent.children).filter((e) => e.namespaceURI === W && e.localName === name);
}
function tables(doc: Document) {
  return children(doc.getElementsByTagNameNS(W, "body")[0], "tbl");
}
function grid(table: Element) {
  const rows = children(table, "tr");
  const cells = rows.map((r) => children(r, "tc"));
  const columns = cells[0]?.length ?? 0;
  const layout = children(table, "tblGrid")[0];
  const widths = layout ? children(layout, "gridCol") : [];
  const unsafe = new Set([
    "gridSpan",
    "vMerge",
    "hMerge",
    "gridBefore",
    "gridAfter",
    "tbl",
    "ins",
    "del",
    "moveFrom",
    "moveTo",
    "bookmarkStart",
    "bookmarkEnd",
    "drawing",
    "object",
    "sdt",
    "hyperlink",
    "commentReference",
    "commentRangeStart",
    "commentRangeEnd",
    "fldSimple",
    "fldChar",
    "pict",
    "cellIns",
    "cellDel",
    "cellMerge",
    "footnoteReference",
    "endnoteReference",
  ]);
  const locked =
    !columns ||
    widths.length !== columns ||
    cells.some((row) => row.length !== columns) ||
    Array.from(table.getElementsByTagName("*")).some(
      (el) => el.namespaceURI !== W || unsafe.has(el.localName) || el.localName.endsWith("Change"),
    );
  return {rows, cells, columns, widths, locked};
}

function pictures(doc: Document, files: Record<string, Uint8Array>) {
  const rels = files["word/_rels/document.xml.rels"];
  if (!rels) return [];
  const xml = new TextDecoder().decode(rels);
  if (/<!DOCTYPE|<!ENTITY/i.test(xml)) return [];
  const links = new Map<string, string>();
  const relationships = new DOMParser().parseFromString(xml, "application/xml");
  for (const rel of Array.from(relationships.documentElement.children)) {
    const target = rel.getAttribute("Target") ?? "";
    if (
      rel.getAttribute("Type") === R + "/image" &&
      !rel.hasAttribute("TargetMode") &&
      /^media\/[^/\\]+[.](png|jpe?g)$/i.test(target)
    ) {
      links.set(rel.getAttribute("Id") ?? "", "word/" + target);
    }
  }
  const images = Array.from(doc.getElementsByTagNameNS(A, "blip"));
  const uses = new Map<string, number>();
  for (const image of images) {
    const path = links.get(image.getAttributeNS(R, "embed") ?? "");
    if (path) uses.set(path, (uses.get(path) ?? 0) + 1);
  }
  return images.flatMap((blip) => {
    const path = links.get(blip.getAttributeNS(R, "embed") ?? "");
    if (!path || !files[path]) return [];
    let frame = blip.parentElement;
    while (frame && !(frame.namespaceURI === WP && frame.localName === "inline")) frame = frame.parentElement;
    if (!frame || frame.getElementsByTagNameNS(A, "blip").length !== 1) return [];
    const size = frame.getElementsByTagNameNS(WP, "extent")[0];
    const locked =
      !size ||
      !!frame.getElementsByTagNameNS(A, "srcRect").length ||
      (uses.get(path) ?? 0) > 1 ||
      Object.keys(files).some(
        (k) =>
          k.startsWith("word/") &&
          k.endsWith(".rels") &&
          k !== "word/_rels/document.xml.rels" &&
          new TextDecoder().decode(files[k]).includes(path.slice(5)),
      );
    return [{frame, path, size, locked}];
  });
}

export function inspectObjects(
  doc: Document,
  files: Record<string, Uint8Array>,
  indices: Map<Element, number>,
) {
  const blobs = new Map<string, Blob>();
  const frames = new Map<Element, {paragraph: number; offset: number}>();
  for (const [p, paragraph] of indices) {
    if (!p.getElementsByTagNameNS(WP, "inline").length) continue;
    let offset = 0;
    for (const node of Array.from(p.getElementsByTagName("*"))) {
      if (node.namespaceURI === W && node.localName === "t") offset += node.textContent?.length ?? 0;
      if (node.namespaceURI === WP && node.localName === "inline") frames.set(node, {paragraph, offset});
    }
  }
  const widths = tables(doc).map((table) => {
    const layout = children(table, "tblGrid")[0];
    return layout ? children(layout, "gridCol").map((c) => Number(c.getAttributeNS(W, "w"))) : [];
  });
  return {
    widths,
    tables: tables(doc).map((t) => {
      const g = grid(t);
      return {rows: g.rows.length, columns: g.columns, locked: g.locked};
    }),
    pictures: pictures(doc, files).map(({path, locked, frame, size}) => {
      const blob =
        blobs.get(path) ??
        new Blob([new Uint8Array(files[path])], {
          type: /\.png$/i.test(path) ? "image/png" : "image/jpeg",
        });
      blobs.set(path, blob);
      const width = Number(size?.getAttribute("cx")) / 635;
      const height = Number(size?.getAttribute("cy")) / 635;
      const description = frame.getElementsByTagNameNS(WP, "docPr")[0]?.getAttribute("descr");
      const position =
        width > 0 &&
        height > 0 &&
        Number.isFinite(width * height) &&
        !frame.getElementsByTagNameNS(A, "srcRect").length
          ? frames.get(frame)
          : undefined;
      return {path, locked, blob, width, height, description, position};
    }),
  };
}

function emptyCell(cell: Element) {
  const clone = cell.cloneNode(true) as Element;
  const para = children(clone, "p")[0];
  for (const child of Array.from(clone.children)) if (child.localName !== "tcPr") child.remove();
  const p = cell.ownerDocument.createElementNS(W, "w:p");
  const props = para && children(para, "pPr")[0];
  if (props) p.append(props);
  clone.append(p);
  return clone;
}

export function editStructure(doc: Document, files: Record<string, Uint8Array>, action: ObjectAction) {
  if (action.kind === "picture") {
    const pic = pictures(doc, files)[action.index];
    const {file, width, height} = action;
    if (
      !pic ||
      pic.locked ||
      width <= 0 ||
      height <= 0 ||
      !Number.isFinite(width * height) ||
      file.length > 8 * 1024 * 1024
    )
      throw new Error();
    const magic = /\.png$/i.test(pic.path) ? [137, 80, 78, 71, 13, 10, 26, 10] : [255, 216, 255];
    if (!magic.every((v, i) => file[i] === v)) throw new Error();
    const scale = Math.min(
      Number(pic.size.getAttribute("cx")) / width,
      Number(pic.size.getAttribute("cy")) / height,
    );
    if (!(scale > 0 && Number.isFinite(scale))) throw new Error();
    for (const el of [
      pic.size,
      ...Array.from(pic.frame.getElementsByTagNameNS(A, "ext")).filter((e) => e.hasAttribute("cx")),
    ]) {
      el.setAttribute("cx", String(Math.max(1, Math.round(width * scale))));
      el.setAttribute("cy", String(Math.max(1, Math.round(height * scale))));
    }
    files[pic.path] = file;
    return;
  }
  const table = tables(doc)[action.table];
  if (!table) throw new Error();
  const {rows, cells, columns, widths, locked} = grid(table);
  const {at, remove} = action;
  const count = action.kind === "row" ? rows.length : columns;
  if (locked || !Number.isInteger(at) || at < 0 || at >= count || (remove && count === 1)) throw new Error();
  if (action.kind === "row") {
    if (remove) {
      rows[at].remove();
      return;
    }
    const template =
      at === 0 && rows[0].getElementsByTagNameNS(W, "tblHeader").length && rows.length > 1 ? 1 : at;
    const row = doc.createElementNS(W, "w:tr");
    for (const cell of cells[template]) row.append(emptyCell(cell));
    rows[at].after(row);
    return;
  }
  if (!remove && columns >= 63) throw new Error();
  const sizes = widths.map((el) => Number(el.getAttributeNS(W, "w")));
  if (sizes.some((n) => !Number.isFinite(n) || n <= 0)) throw new Error();
  const total = sizes.reduce((a, b) => a + b, 0);
  if (remove) widths[at].remove();
  else widths[at].after(widths[at].cloneNode(true));
  for (const row of cells) {
    if (remove) row[at].remove();
    else row[at].after(emptyCell(row[at]));
  }
  const updated = grid(table);
  const sum = updated.widths.reduce((n, col) => n + Number(col.getAttributeNS(W, "w")), 0);
  let remaining = total;
  updated.widths.forEach((col, i) => {
    const width =
      i === updated.columns - 1 ? remaining : Math.round((Number(col.getAttributeNS(W, "w")) * total) / sum);
    if (width < 1) throw new Error();
    remaining -= width;
    col.setAttributeNS(W, "w:w", String(width));
    for (const row of updated.cells) {
      const w = row[i].getElementsByTagNameNS(W, "tcW")[0];
      if (w) {
        w.setAttributeNS(W, "w:type", "dxa");
        w.setAttributeNS(W, "w:w", String(width));
      }
    }
  });
}
