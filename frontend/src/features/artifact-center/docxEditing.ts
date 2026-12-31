import {unzipSync, zipSync} from "fflate";
import {editStructure, inspectObjects, type ObjectAction} from "./wordObjects";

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
export type WordRange = {start: number; end: number; style: Omit<WordFormat, "align">};
export type ParagraphEdit = {text: string; format: WordFormat; ranges?: WordRange[]};

// Offsets use UTF-16, matching textarea selectionStart and selectionEnd.
export function paintRange(ranges: WordRange[], start: number, end: number, patch?: WordRange["style"]) {
  const result: WordRange[] = [];
  const boundaries = Array.from(new Set([start, end, ...ranges.flatMap((r) => [r.start, r.end])])).sort(
    (a, b) => a - b,
  );
  let index = 0;
  for (let i = 1; i < boundaries.length; i++) {
    const left = boundaries[i - 1],
      right = boundaries[i];
    while (index < ranges.length && ranges[index].end <= left) index++;
    const prior = ranges[index]?.start <= left ? ranges[index].style : {};
    const style = left >= start && right <= end ? (patch ? {...prior, ...patch} : {}) : {...prior};
    for (const key of Object.keys(style) as (keyof WordRange["style"])[])
      if (style[key] === undefined) delete style[key];
    if (!Object.keys(style).length) continue;
    const last = result.at(-1);
    if (last?.end === left && JSON.stringify(last.style) === JSON.stringify(style)) last.end = right;
    else result.push({start: left, end: right, style});
  }
  return result;
}

export function shiftRanges(ranges: WordRange[], before: string, after: string) {
  if (!ranges.length || before === after) return ranges;
  const {prefix, removed, added} = difference(before, after);
  const start = prefix.length,
    end = start + removed.length,
    delta = added.length - removed.length;
  const result: WordRange[] = [];
  for (const r of ranges) {
    if (r.end <= start) result.push(r);
    else if (r.start >= end) result.push({...r, start: r.start + delta, end: r.end + delta});
    else if (r.start <= start && r.end >= end) {
      if (r.end + delta > r.start) result.push({...r, end: r.end + delta});
    } else if (r.start < start) result.push({...r, end: start});
    else if (r.end > end) result.push({...r, start: start + added.length, end: r.end + delta});
  }
  return result;
}

function formatRanges(p: Element, ranges: WordRange[], offset: number) {
  if (!ranges.length) return;
  let i = 0;
  for (const run of direct(p, "r")) {
    const text = direct(run, "t")
      .map((n) => n.textContent ?? "")
      .join("");
    const end = offset + text.length;
    while (i < ranges.length && ranges[i].end <= offset) i++;
    if (!text || !ranges[i] || ranges[i].start >= end) {
      offset = end;
      continue;
    }
    let pos = offset;
    while (pos < end) {
      const range = ranges[i];
      const inside = range && range.start <= pos;
      const stop = Math.min(end, inside ? range.end : (range?.start ?? end));
      const copy = run.cloneNode(false) as Element;
      const props = direct(run, "rPr")[0];
      if (props) copy.append(props.cloneNode(true));
      const node = p.ownerDocument.createElementNS(W, "w:t");
      node.setAttributeNS("http://www.w3.org/XML/1998/namespace", "xml:space", "preserve");
      node.textContent = text.slice(pos - offset, stop - offset);
      copy.append(node);
      if (inside) applyRunFormat(copy, range.style);
      run.before(copy);
      pos = stop;
      if (range?.end === stop) i++;
    }
    run.remove();
    offset = end;
  }
}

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
  for (const run of runs) applyRunFormat(run, style);
}
function applyRunFormat(run: Element, style: WordFormat) {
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

function readPaper(section?: Element) {
  const size = section && direct(section, "pgSz")[0];
  const margin = section && direct(section, "pgMar")[0];
  const dimension = (el: Element | undefined, key: string, fallback: number, min: number) => {
    const raw = el?.getAttributeNS(W, key);
    const value = Number(raw);
    return raw && Number.isInteger(value) && value >= min && value <= 31680 ? value : fallback;
  };
  const landscape = size?.getAttributeNS(W, "orient") === "landscape";
  const width = dimension(size, "w", landscape ? 16838 : 11906, 1440);
  const height = dimension(size, "h", landscape ? 11906 : 16838, 1440);
  const edge = (key: string, extent: number) => Math.min(dimension(margin, key, 1417, 0), extent * 0.45);
  return {
    width,
    height,
    left: edge("left", width),
    right: edge("right", width),
    top: edge("top", height),
    bottom: edge("bottom", height),
  };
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
  const blocks = paragraphs(xml);
  // Keep editing indices stable while traversing paragraphs in document order for display.
  const indices = new Map(blocks.map(({p}, index) => [p, index]));
  const order = Array.from(xml.getElementsByTagNameNS(W, "p")).flatMap((p) => {
    const index = indices.get(p);
    return index === undefined ? [] : [index];
  });
  const styleSheet = files["word/styles.xml"] ? parse(files["word/styles.xml"]) : undefined;
  const definitions = new Map<string, Element>();
  let defaultStyle = "";
  for (const style of Array.from(styleSheet?.getElementsByTagNameNS(W, "style") ?? [])) {
    const id = style.getAttributeNS(W, "styleId");
    if (!id) continue;
    definitions.set(id, style);
    if (
      style.getAttributeNS(W, "type") === "paragraph" &&
      ["1", "true", "on"].includes(style.getAttributeNS(W, "default") ?? "")
    )
      defaultStyle = id;
  }
  const startsPage = new Set<number>();
  const body = xml.getElementsByTagNameNS(W, "body")[0];
  const lastPaper = readPaper(direct(body, "sectPr")[0]);
  const papers = blocks.map(() => lastPaper);
  let paper = lastPaper;
  // A paragraph section break describes the section ending at that paragraph.
  for (let i = order.length - 1; i >= 0; i--) {
    const index = order[i];
    const {p, cell} = blocks[index];
    const pp = !cell && direct(p, "pPr")[0];
    const section = pp && direct(pp, "sectPr")[0];
    if (section) paper = readPaper(section);
    papers[index] = paper;
  }
  const spans: WordRange[][] = blocks.map(() => []);
  const endsPage = new Set<number>();
  const chain = (id: string) => {
    const result: Element[] = [];
    const seen = new Set<string>();
    while (id && !seen.has(id) && result.length < 32) {
      const node = definitions.get(id);
      if (!node) break;
      result.push(node);
      seen.add(id);
      id = direct(node, "basedOn")[0]?.getAttributeNS(W, "val") ?? "";
    }
    return result;
  };
  const styles = blocks.map(({p, cell}, index): WordFormat => {
    const pp = direct(p, "pPr")[0];
    const runs = direct(p, "r");
    const val = (el?: Element) => el?.getAttributeNS(W, "val");
    const inherited = chain((pp && val(direct(pp, "pStyle")[0])) || defaultStyle);
    const paraProps = [pp, ...inherited.map((n) => direct(n, "pPr")[0])];
    const property = (sources: (Element | undefined)[], tag: string) => {
      for (const node of sources) {
        const found = node && direct(node, tag)[0];
        if (found) return found;
      }
    };
    const enabled = (node?: Element) => !!node && !["0", "false", "off"].includes(val(node) ?? "");
    if (!cell) {
      if (enabled(property(paraProps, "pageBreakBefore"))) startsPage.add(index);
      const section = pp && direct(pp, "sectPr")[0];
      if (section && !["continuous", "nextColumn"].includes(val(direct(section, "type")[0]) ?? ""))
        endsPage.add(index);
      let hasText = false;
      for (const child of Array.from(p.getElementsByTagNameNS(W, "*"))) {
        if (child.localName === "t" && child.textContent) hasText = true;
        if (child.localName === "br" && child.getAttributeNS(W, "type") === "page") {
          (hasText ? endsPage : startsPage).add(index);
        }
      }
    }
    const style: WordFormat = {};
    {
      const align = val(property(paraProps, "jc"));
      if (align === "center" || align === "right" || align === "both" || align === "left")
        style.align = align;
    }
    const runStyle = (run?: Element): WordFormat => {
      const props = run && direct(run, "rPr")[0];
      const chars = chain((props && val(direct(props, "rStyle")[0])) || "");
      const runProps = [props, ...chars.concat(inherited).map((n) => direct(n, "rPr")[0])];
      const style: WordFormat = {};
      const fonts = property(runProps, "rFonts");
      const family = fonts?.getAttributeNS(W, "eastAsia") || fonts?.getAttributeNS(W, "ascii");
      if (family) style.family = family;
      const size = Number(val(property(runProps, "sz"))) / 2;
      if (size >= 5 && size <= 96) style.size = size;
      for (const [tag, key] of [
        ["b", "bold"],
        ["i", "italic"],
      ] as const) {
        const node = property(runProps, tag);
        if (node) style[key] = enabled(node);
      }
      return style;
    };
    if (
      runs.length > 1 &&
      Array.from(p.children).every((el) => el.localName === "pPr" || el.localName === "r")
    ) {
      let start = 0;
      for (const run of runs) {
        const end = start + direct(run, "t").reduce((n, t) => n + (t.textContent?.length ?? 0), 0);
        if (end > start) spans[index].push({start, end, style: runStyle(run)});
        start = end;
      }
    }
    return {...style, ...runStyle(runs[0])};
  });
  const rows = blocks.map(({p, cell}, index) => {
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
  function pack(edits: ReadonlyMap<number, string | ParagraphEdit>, action?: ObjectAction) {
    const copy = xml.cloneNode(true) as Document;
    const paras = paragraphs(copy);
    for (const [index, edit] of edits) {
      const value = typeof edit === "string" ? edit : edit.text;
      const style = typeof edit === "string" ? {} : edit.format;
      if (!rows[index]?.editable || /[\r\t]/.test(value) || value.length > 50000) throw new Error();
      const ranges = typeof edit === "string" ? [] : (edit.ranges ?? []);
      if (
        ranges.length > 1000 ||
        ranges.some(
          (r, i) =>
            !Number.isInteger(r.start) ||
            !Number.isInteger(r.end) ||
            r.start < (ranges[i - 1]?.end ?? 0) ||
            r.end <= r.start ||
            r.end > value.length,
        )
      )
        throw new Error();
      if (value === rows[index].text && !Object.keys(style).length && !ranges.length) continue;
      const [first, ...extra] = value.split("\n");
      if (extra.length > 1000) throw new Error();
      const {p} = paras[index];
      if (first !== rows[index].text) change(p, rows[index].text, first);
      applyFormat(p, style);
      formatRanges(p, ranges, 0);
      let offset = first.length + 1;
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
        formatRanges(next, ranges, offset);
        offset += line.length + 1;
        last.after(next);
        last = next;
      }
    }
    const output = {...files};
    if (action) editStructure(copy, output, action);
    const content = strToU8(new XMLSerializer().serializeToString(copy));
    parse(content);
    return zipSync({...output, [MAIN]: content}, {level: 1});
  }
  return {
    rows,
    pack,
    objects: inspectObjects(xml, files, indices),
    displayRows: order.map((index) => rows[index]),
    startsPage,
    endsPage,
    styles,
    spans,
    papers,
    lastPaper,
    save(edits: ReadonlyMap<number, string | ParagraphEdit>, name: string) {
      return new File([new Uint8Array(pack(edits))], name, {type: TYPE});
    },
  };
}
