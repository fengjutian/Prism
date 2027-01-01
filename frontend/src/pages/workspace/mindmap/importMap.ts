import {strFromU8, unzipSync} from "fflate";
import {blank, parseMap, topic, type Topic, type MapDoc} from "./model";

function checked(d: MapDoc) {
  return parseMap(JSON.stringify(d));
}
function append(parent: Topic, text: string) {
  const lines =
    text
      .trim()
      .replace(/\s+/g, " ")
      .match(/.{1,98}/gu) ?? [];
  for (const line of lines) parent.children.push(topic(line));
  if (parent.children.length > 500) throw Error();
  return parent.children.at(-1) ?? parent;
}
export function outline(raw: string, title: string) {
  const doc = blank(title),
    stack: {level: number; node: Topic}[] = [];
  for (const line of raw.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const heading = /^(#{1,6})\s+(.+)/.exec(line);
    const level = heading
      ? heading[1].length
      : 7 + (line.match(/^\s*/)?.[0] ?? "").replaceAll("\t", "  ").length;
    while (stack.length && stack[stack.length - 1].level >= level) stack.pop();
    const parent = stack.at(-1)?.node ?? doc.root;
    const node = append(parent, heading?.[2] ?? line.trim().replace(/^([-+*]|\d+\.)\s+/, ""));
    stack.push({level, node});
  }
  if (doc.root.children.length === 1) doc.root = doc.root.children[0];
  else if (!doc.root.children.length) throw Error();
  return checked(doc);
}

function xml(bytes: Uint8Array) {
  const raw = strFromU8(bytes);
  if (/<!DOCTYPE/i.test(raw)) throw Error();
  const d = new DOMParser().parseFromString(raw, "application/xml");
  if (d.querySelector("parsererror")) throw Error();
  return d;
}
function tags(parent: Document | Element, name: string) {
  return Array.from(parent.getElementsByTagNameNS("*", name));
}
function words(el: Element) {
  return tags(el, "t")
    .map((n) => n.textContent)
    .join("")
    .trim();
}

export function archive(bytes: Uint8Array, ext: string, title: string) {
  let total = 0;
  const parts = unzipSync(bytes, {
    filter(f) {
      if (
        !/^(content\.json|word\/document\.xml|ppt\/(_rels\/presentation\.xml\.rels|presentation\.xml|slides\/slide\d+\.xml)|xl\/(_rels\/workbook\.xml\.rels|(sharedStrings|workbook|worksheets\/sheet\d+)\.xml))$/.test(
          f.name,
        )
      )
        return false;
      total += f.originalSize;
      if (total > 12_000_000) throw Error();
      return true;
    },
  });
  const doc = blank(title);
  if (ext === "xmind") {
    type X = {title: string; id?: string; structureClass?: string; children?: {attached?: X[]}};
    const sheets = JSON.parse(strFromU8(parts["content.json"]));
    if (sheets.length !== 1) throw Error();
    const root: X = sheets[0].rootTopic;
    function convert(n: X, depth: number): Topic {
      if (depth > 12 || typeof n.title !== "string") throw Error();
      const node = topic(n.title);
      if (n.id && /^[\w-]{1,80}$/.test(n.id)) node.id = n.id;
      node.children = (n.children?.attached ?? []).map((c) => convert(c, depth + 1));
      return node;
    }
    doc.root = convert(root, 1);
    if (root.structureClass?.includes("org-chart")) doc.layout = "org";
    else if (root.structureClass?.includes("logic")) doc.layout = "right";
    return checked(doc);
  }
  if (ext === "docx") {
    const paragraphs = tags(xml(parts["word/document.xml"]), "p");
    return outline(
      paragraphs
        .map((p) => {
          const style = tags(p, "pStyle")[0]?.getAttribute("w:val") ?? "";
          const level = /heading([1-6])/i.exec(style);
          return (level ? `${"#".repeat(Number(level[1]))} ` : "") + words(p);
        })
        .join("\n"),
      title,
    );
  }
  const names = Object.keys(parts).sort((a, b) => a.localeCompare(b, "en", {numeric: true}));
  // The order in the package directory can differ from the order visible in Office.
  function ordered(folder: string, relsPath: string, entries: Element[]) {
    const available = names.filter((n) => n.startsWith(folder));
    if (!parts[relsPath]) return available;
    const links = new Map(
      tags(xml(parts[relsPath]), "Relationship")
        .filter((rel) => rel.getAttribute("TargetMode") !== "External")
        .map((rel) => [rel.getAttribute("Id"), rel.getAttribute("Target")]),
    );
    return entries.map((entry) => {
      const id = Array.from(entry.attributes).find((attr) => attr.localName === "id" && attr.prefix)?.value;
      const target = id && links.get(id);
      if (!target) throw Error();
      const path = target.startsWith("/") ? target.slice(1) : `${folder.split("/")[0]}/${target}`;
      if (!available.includes(path)) throw Error();
      return path;
    });
  }
  if (ext === "pptx") {
    const slides = parts["ppt/presentation.xml"] ? tags(xml(parts["ppt/presentation.xml"]), "sldId") : [];
    for (const path of ordered("ppt/slides/", "ppt/_rels/presentation.xml.rels", slides)) {
      const [first, ...rest] = tags(xml(parts[path]), "p").map(words).filter(Boolean);
      if (!first) continue;
      const slide = append(doc.root, first);
      for (const line of rest) append(slide, line);
    }
  } else if (ext === "xlsx") {
    const strings = parts["xl/sharedStrings.xml"]
      ? tags(xml(parts["xl/sharedStrings.xml"]), "si").map(words)
      : [];
    const sheets = tags(xml(parts["xl/workbook.xml"]), "sheet");
    ordered("xl/worksheets/", "xl/_rels/workbook.xml.rels", sheets).forEach((path, i) => {
      const sheet = append(doc.root, sheets[i]?.getAttribute("name") || path);
      for (const row of tags(xml(parts[path]), "row")) {
        const cells = tags(row, "c").map((c) => {
          const v = tags(c, "v")[0]?.textContent ?? "";
          return c.getAttribute("t") === "s" ? strings[Number(v)] : words(c) || v;
        });
        append(sheet, cells.filter(Boolean).join(" · "));
      }
    });
  }
  if (!doc.root.children.length) throw Error();
  return checked(doc);
}
export async function importMap(file: File) {
  if (file.size > 20_000_000) throw Error();
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  const title = file.name.replace(/\.[^.]+$/, "").slice(0, 90);
  if (ext === "json") return parseMap(await file.text());
  if (["md", "txt"].includes(ext)) return outline(await file.text(), title);
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (ext !== "pdf") return archive(bytes, ext, title);
  const [pdf, worker] = await Promise.all([
    import("pdfjs-dist"),
    import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
  ]);
  pdf.GlobalWorkerOptions.workerSrc = worker.default;
  const task = pdf.getDocument({data: bytes});
  try {
    const source = await task.promise;
    const doc = blank(title);
    if (source.numPages > 200) throw Error();
    for (let i = 1; i <= source.numPages; i++) {
      const page = await source.getPage(i);
      const text = (await page.getTextContent()).items
        .map((it) => ("str" in it ? it.str : ""))
        .join(" ")
        .trim();
      if (text) append(append(doc.root, String(i)), text);
      page.cleanup();
    }
    if (!doc.root.children.length) throw Error();
    return checked(doc);
  } finally {
    await task.destroy();
  }
}
