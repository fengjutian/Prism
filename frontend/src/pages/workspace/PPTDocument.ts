import {strFromU8, unzipSync} from "fflate";

export interface PPTSlide {
  title: string;
  body: string;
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
      if (!/^ppt\/(presentation\.xml|_rels\/presentation\.xml\.rels|slides\/slide\d+\.xml)$/.test(entry.name))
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
    const doc = xml(path.startsWith("/") ? path.slice(1) : `ppt/${path}`);
    const paragraphs = Array.from(doc.getElementsByTagNameNS("*", "p"), (p) =>
      Array.from(p.getElementsByTagNameNS("*", "t"), (node) => node.textContent)
        .join("")
        .trim(),
    ).filter(Boolean);
    return {title: paragraphs[0] ?? "", body: paragraphs.slice(1).join("\n")};
  });
}

export async function buildPPT(slides: PPTSlide[], theme: number) {
  const {default: PowerPoint} = await import("pptxgenjs");
  const deck = new PowerPoint();
  deck.layout = "LAYOUT_WIDE";
  const base = themes[theme].base.slice(1);
  slides.forEach(({title, body}, index) => {
    const slide = deck.addSlide();
    slide.background = {color: index ? "F3F6FA" : base};
    const color = index ? base : "FFFFFF";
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
      w: 11.6,
      h: body ? 1.9 : 4.9,
      fontSize: title.length > 55 ? 22 : 34,
      bold: true,
      color,
      margin: 0,
      fit: "shrink",
    });
    if (body)
      slide.addText(body, {
        x: 0.85,
        y: 3.2,
        w: 11.6,
        h: 3.65,
        fontSize: body.length > 200 ? 15 : 20,
        color,
        margin: 0,
        valign: "top",
        fit: "shrink",
      });
  });
  return deck;
}
