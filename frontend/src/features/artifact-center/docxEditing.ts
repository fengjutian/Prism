import {unzipSync, zipSync} from "fflate";

const strToU8 = (value: string) => new Uint8Array(new TextEncoder().encode(value));

const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
const TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const MAIN = "word/document.xml";
const LIMIT = 32 * 1024 * 1024;
const header = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
const mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml";

export function blankWord(name: string) {
  const zip = zipSync({
    "[Content_Types].xml": strToU8(
      header +
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="' +
        mime +
        '"/></Types>',
    ),
    "_rels/.rels": strToU8(
      header +
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
    ),
    [MAIN]: strToU8(
      header +
        '<w:document xmlns:w="' +
        W +
        '"><w:body><w:p><w:r><w:t/></w:r></w:p><w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1417" w:left="1417" w:bottom="1417" w:right="1417" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>',
    ),
  });
  return new File([new Uint8Array(zip)], name, {type: TYPE});
}

export function difference(before: string, after: string) {
  const a = Array.from(before),
    b = Array.from(after);
  let left = 0,
    right = 0;
  while (left < a.length && left < b.length && a[left] === b[left]) left++;
  while (
    right < a.length - left &&
    right < b.length - left &&
    a[a.length - 1 - right] === b[b.length - 1 - right]
  )
    right++;
  return {
    prefix: a.slice(0, left).join(""),
    removed: a.slice(left, a.length - right).join(""),
    added: b.slice(left, b.length - right).join(""),
    suffix: a.slice(a.length - right).join(""),
  };
}

function parse(bytes: Uint8Array) {
  const xml = new TextDecoder("utf-8", {fatal: true}).decode(bytes);
  if (/<!DOCTYPE|<!ENTITY/i.test(xml)) throw new Error();
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  if (doc.getElementsByTagName("parsererror").length) throw new Error();
  return doc;
}

type CellPosition = {table: number; row: number; column: number; part: number; merged: boolean};
function direct(parent: Element, tag: string) {
  return Array.from(parent.children).filter((el) => el.namespaceURI === W && el.localName === tag);
}

function paragraphs(doc: Document) {
  const body = doc.getElementsByTagNameNS(W, "body")[0];
  if (!body) throw new Error();
  // Keep the original body indices stable for word.edit_paragraph.
  const blocks: {p: Element; cell?: CellPosition}[] = direct(body, "p").map((p) => ({p}));
  direct(body, "tbl").forEach((table, t) => {
    direct(table, "tr").forEach((row, r) => {
      let col = 1;
      for (const cell of direct(row, "tc")) {
        const span = Number(cell.getElementsByTagNameNS(W, "gridSpan")[0]?.getAttributeNS(W, "val") ?? 1);
        const merged =
          span !== 1 ||
          ["vMerge", "hMerge", "tbl", "tcPrChange"].some(
            (tag) => cell.getElementsByTagNameNS(W, tag).length > 0,
          );
        direct(cell, "p").forEach((p, i) => {
          blocks.push({p, cell: {table: t + 1, row: r + 1, column: col, part: i + 1, merged}});
        });
        col += Number.isSafeInteger(span) && span > 0 ? span : 1;
      }
    });
  });
  return blocks;
}

function change(p: Element, original: string, text: string) {
  const {prefix, added, removed} = difference(original, text);
  const begin = prefix.length,
    end = begin + removed.length;
  const nodes = Array.from(p.getElementsByTagNameNS(W, "t"));
  if (!nodes.length) {
    const run = p.ownerDocument.createElementNS(W, "w:r");
    const node = p.ownerDocument.createElementNS(W, "w:t");
    run.append(node);
    p.append(run);
    nodes.push(node);
  }
  let offset = 0,
    inserted = false;
  for (const node of nodes) {
    const value = node.textContent ?? "";
    const last = offset + value.length;
    if ((last > begin && offset < end) || (!inserted && begin === end && last >= begin)) {
      node.textContent =
        value.slice(0, Math.max(0, begin - offset)) +
        (inserted ? "" : added) +
        value.slice(Math.max(0, end - offset));
      node.setAttributeNS("http://www.w3.org/XML/1998/namespace", "xml:space", "preserve");
      inserted = true;
    }
    offset = last;
  }
}

export type WordFormat = {
  family?: string;
  size?: number;
  bold?: boolean;
  italic?: boolean;
  align?: "left" | "center" | "right" | "both";
};
export type ParagraphEdit = {text: string; format: WordFormat};

// Keep WordprocessingML properties in schema order, leaving unrelated nodes intact.
const runOrder =
  "rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof snapToGrid vanish webHidden color spacing w kern position sz szCs highlight u effect bdr shd fitText vertAlign rtl cs em lang eastAsianLayout specVanish oMath rPrChange".split(
    " ",
  );
const paraOrder =
  "pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd tabs suppressAutoHyphens kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi adjustRightInd snapToGrid spacing ind contextualSpacing mirrorIndents suppressOverlap jc textDirection textAlignment textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange".split(
    " ",
  );
function property(parent: Element, tag: string, order: string[]) {
  const existing = direct(parent, tag)[0];
  if (existing) return existing;
  const node = parent.ownerDocument.createElementNS(W, "w:" + tag);
  const later = Array.from(parent.children).find((el) => order.indexOf(el.localName) > order.indexOf(tag));
  parent.insertBefore(node, later ?? null);
  return node;
}
function applyFormat(p: Element, style: WordFormat) {
  if (style.align)
    property(property(p, "pPr", ["pPr", "r"]), "jc", paraOrder).setAttributeNS(W, "w:val", style.align);
  if (!style.family && !style.size && style.bold === undefined && style.italic === undefined) return;
  const runs = direct(p, "r");
  if (!runs.length) {
    const run = p.ownerDocument.createElementNS(W, "w:r");
    p.append(run);
    runs.push(run);
  }
  for (const run of runs) {
    const props = property(run, "rPr", ["rPr", "t"]);
    if (style.family) {
      const fonts = property(props, "rFonts", runOrder);
      for (const attr of ["asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"])
        fonts.removeAttributeNS(W, attr);
      for (const name of ["ascii", "hAnsi", "eastAsia", "cs"])
        fonts.setAttributeNS(W, "w:" + name, style.family);
    }
    for (const [name, val] of [
      ["b", style.bold],
      ["i", style.italic],
    ] as const) {
      if (val !== undefined)
        for (const tag of [name, name + "Cs"])
          property(props, tag, runOrder).setAttributeNS(W, "w:val", val ? "1" : "0");
    }
    if (style.size)
      for (const tag of ["sz", "szCs"])
        property(props, tag, runOrder).setAttributeNS(W, "w:val", String(Math.round(style.size * 2)));
  }
}

export function openDocx(bytes: Uint8Array) {
  if (bytes.length > LIMIT) throw new Error();
  const seen = new Set<string>();
  let size = 0;
  const files = unzipSync(bytes, {
    filter: (entry) => {
      const name = entry.name;
      size += entry.originalSize;
      if (
        size > LIMIT ||
        seen.size >= 2000 ||
        seen.has(name) ||
        /(^|\/)(?:\.\.|__proto__|constructor|prototype)(\/|$)|^\/|\\|vbaproject\.bin|_xmlsignatures/i.test(
          name,
        )
      )
        throw new Error();
      seen.add(name);
      return true;
    },
  });
  if (
    !files[MAIN] ||
    !files["[Content_Types].xml"] ||
    !new TextDecoder().decode(files["[Content_Types].xml"]).includes(mime)
  )
    throw new Error();
  const settings = files["word/settings.xml"];
  if (
    settings &&
    ["documentProtection", "writeProtection", "trackRevisions"].some(
      (tag) => parse(settings).getElementsByTagNameNS(W, tag).length,
    )
  )
    throw new Error();
  const xml = parse(files[MAIN]);
  const rows = paragraphs(xml).map(({p, cell}, index) => {
    const runs = Array.from(p.children);
    const editable =
      !cell?.merged &&
      !p.getElementsByTagNameNS(W, "sectPr").length &&
      runs.every(
        (r) =>
          r.namespaceURI === W &&
          (r.localName === "pPr" ||
            (r.localName === "r" &&
              Array.from(r.children).every(
                (c) => c.namespaceURI === W && ["t", "rPr"].includes(c.localName),
              ))),
      ) &&
      !p.getElementsByTagNameNS(W, "pPrChange").length &&
      !p.getElementsByTagNameNS(W, "rPrChange").length;
    const text = Array.from(p.getElementsByTagNameNS(W, "t"), (t) => t.textContent ?? "").join("");
    return {index, text, editable, cell};
  });
  return {
    rows,
    save(edits: ReadonlyMap<number, string | ParagraphEdit>, name: string) {
      const copy = xml.cloneNode(true) as Document;
      const paras = paragraphs(copy);
      for (const [index, edit] of edits) {
        const value = typeof edit === "string" ? edit : edit.text;
        const style = typeof edit === "string" ? {} : edit.format;
        if (!rows[index]?.editable || /[\r\t]/.test(value) || value.length > 50000) throw new Error();
        if (value === rows[index].text && !Object.keys(style).length) continue;
        const [first, ...extra] = value.split("\n");
        if (extra.length > 1000) throw new Error();
        const {p} = paras[index];
        if (first !== rows[index].text) change(p, rows[index].text, first);
        applyFormat(p, style);
        let last = p;
        for (const line of extra) {
          const next = copy.createElementNS(W, "w:p");
          const format = direct(p, "pPr")[0];
          if (format) {
            const props = format.cloneNode(true) as Element;
            for (const tag of ["pageBreakBefore", "keepNext", "outlineLvl"])
              for (const node of direct(props, tag)) node.remove();
            for (const style of direct(props, "pStyle")) {
              if (/^(Title|Heading\d|Subtitle|Caption)/i.test(style.getAttributeNS(W, "val") ?? ""))
                style.remove();
            }
            next.append(props);
          }
          change(next, "", line);
          applyFormat(next, style);
          last.after(next);
          last = next;
        }
      }
      const content = strToU8(new XMLSerializer().serializeToString(copy));
      parse(content);
      const result = zipSync({...files, [MAIN]: content}, {level: 1});
      return new File([new Uint8Array(result)], name, {type: TYPE});
    },
  };
}
