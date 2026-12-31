import {strFromU8, unzipSync} from "fflate";

export interface PPTSlide {
  title: string;
  body: string;
  notes?: string;
  seconds?: number;
  layout?: "cover" | "body" | "split" | "cards" | "end";
  sourceIndex?: number;
  align?: "left" | "center" | "right";
  fontSize?: number;
}
export function layoutOf(slide: PPTSlide, index: number) {
  return slide.layout ?? (index === 0 ? "cover" : "body");
}
export function cardLines(body: string) {
  const lines = body.split("\n");
  return lines.length <= 3 ? lines : [lines[0], lines[1], lines.slice(2).join("\n")];
}
export const themes = [
  {base: "#123553", accent: "#4ed8c2"},
  {base: "#34265e", accent: "#c9aaff"},
  {base: "#682b27", accent: "#ffb167"},
  {base: "#12493e", accent: "#b5db77"},
];

export function fromOutline(text: string): PPTSlide[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const split = line.search(/[。；]|[：:]\s/);
      return split > 0
        ? {title: line.slice(0, split + 1), body: line.slice(split + 1).trim()}
        : {title: line, body: ""};
    });
}

export async function readPPT(data: ArrayBuffer): Promise<PPTSlide[]> {
  if (data.byteLength > 50 * 1024 * 1024) throw new Error();
  let size = 0;
  const files = unzipSync(new Uint8Array(data), {
    filter: (entry) => {
      if (
        !/^ppt\/(presentation\.xml|_rels\/presentation\.xml\.rels|slides\/slide\d+\.xml|slides\/_rels\/slide\d+\.xml\.rels|notesSlides\/notesSlide\d+\.xml)$/.test(
          entry.name,
        )
      )
        return false;
      size += entry.originalSize;
      if (size > 16 * 1024 * 1024) throw new Error();
      return true;
    },
  });
  function xml(path: string) {
    if (!files[path]) throw new Error();
    const doc = new DOMParser().parseFromString(strFromU8(files[path]), "application/xml");
    if (doc.querySelector("parsererror")) throw new Error();
    return doc;
  }
  const targets = new Map(
    Array.from(xml("ppt/_rels/presentation.xml.rels").getElementsByTagNameNS("*", "Relationship"), (rel) => [
      rel.getAttribute("Id"),
      rel.getAttribute("Target"),
    ]),
  );
  const ids = Array.from(xml("ppt/presentation.xml").getElementsByTagNameNS("*", "sldId"));
  if (!ids.length) throw new Error();
  return ids.map((id) => {
    const path = targets.get(id.getAttribute("r:id"));
    if (!path) throw new Error();
    const slidePath = path.startsWith("/") ? path.slice(1) : "ppt/".concat(path);
    const doc = xml(slidePath);
    const paragraphs = Array.from(doc.getElementsByTagNameNS("*", "p"), (p) =>
      Array.from(p.getElementsByTagNameNS("*", "t"), (node) => node.textContent)
        .join("")
        .trim(),
    ).filter(Boolean);
    const result: PPTSlide = {title: paragraphs[0] ?? "", body: paragraphs.slice(1).join("\n")};
    const rels = slidePath.replace("slides/", "slides/_rels/").concat(".rels");
    if (files[rels]) {
      const target = Array.from(xml(rels).getElementsByTagNameNS("*", "Relationship"))
        .find((rel) => rel.getAttribute("Type")?.endsWith("/notesSlide"))
        ?.getAttribute("Target");
      const notesPath = target?.replace(/^(?:\.\.\/|\/ppt\/)/, "ppt/");
      if (notesPath && files[notesPath]) {
        const shape = Array.from(xml(notesPath).getElementsByTagNameNS("*", "sp")).find(
          (sp) => sp.getElementsByTagNameNS("*", "ph")[0]?.getAttribute("type") === "body",
        );
        const notes =
          shape &&
          Array.from(shape.getElementsByTagNameNS("*", "p"), (p) => p.textContent?.trim())
            .join("\n")
            .trim();
        if (notes) result.notes = notes;
      }
    }
    return result;
  });
}

export async function buildPPT(slides: PPTSlide[], theme: number) {
  const {default: PowerPoint} = await import("pptxgenjs");
  const deck = new PowerPoint();
  deck.layout = "LAYOUT_WIDE";
  const base = themes[theme].base.slice(1);
  slides.forEach((item, index) => {
    const {title, body} = item;
    const layout = layoutOf(item, index);
    const dark = layout === "cover" || layout === "end";
    const split = layout === "split";
    const align = item.align ?? (layout === "end" ? "center" : "left");
    const slide = deck.addSlide();
    if (item.notes) slide.addNotes(item.notes);
    slide.background = {color: dark ? base : "F3F6FA"};
    const color = dark ? "FFFFFF" : base;
    slide.addShape(deck.ShapeType.rect, {
      x: 0.85,
      y: 0.8,
      w: 1,
      h: 0.09,
      fill: {color: themes[theme].accent.slice(1)},
      line: {transparency: 100},
    });
    slide.addText(title, {
      x: 0.85,
      y: 1.2,
      w: split ? 5 : 11.6,
      h: body && !split ? 1.9 : 4.9,
      align,
      fontSize: item.fontSize ?? (title.length > 55 ? 22 : 34),
      bold: true,
      color,
      margin: 0,
      fit: "shrink",
    });
    if (layout === "cards" && body) {
      const lines = cardLines(body);
      const step = 11.8 / lines.length;
      lines.forEach((line, i) => {
        slide.addText(line, {
          x: 0.85 + i * step,
          y: 3.2,
          w: step - 0.2,
          h: 3.3,
          color,
          align,
          margin: 12,
          fill: {color: "FFFFFF"},
          fontSize: 18,
          fit: "shrink",
        });
      });
    } else if (body)
      slide.addText(body, {
        x: split ? 6.4 : 0.85,
        y: split ? 1.2 : 3.2,
        w: split ? 6 : 11.6,
        h: split ? 4.9 : 3.65,
        align,
        fontSize: body.length > 200 ? 15 : 20,
        color,
        margin: 0,
        valign: split ? "middle" : "top",
        fit: "shrink",
      });
  });
  return deck;
}
