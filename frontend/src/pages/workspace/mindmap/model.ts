import {strToU8, zipSync} from "fflate";
import {type Evidence, readEvidence} from "./evidence";

export type Topic = Evidence & {id: string; text: string; children: Topic[]};
export const layouts = ["radial", "right", "org", "outline"] as const;
export const colors = {
  teal: ["#115e59", "#0f766e", "#0369a1", "#6d28d9", "#b45309"],
  blue: ["#172554", "#1d4ed8", "#0369a1", "#4338ca"],
  plum: ["#581c87", "#7e22ce", "#be185d", "#9f1239"],
};
export type MapDoc = {
  version: "1.0";
  layout: (typeof layouts)[number];
  theme: keyof typeof colors;
  root: Topic;
  base?: string;
};
export function topic(text: string): Topic {
  return {id: crypto.randomUUID(), text, children: []};
}
export function blank(text: string): MapDoc {
  return {version: "1.0", theme: "teal", layout: "radial", root: topic(text)};
}

export function parseMap(raw: string): MapDoc {
  if (raw.length > 1000000) throw Error();
  const d = JSON.parse(raw.trim().replace(/^```(?:json)?\s*|\s*```$/gi, ""));
  const seen = new Set<string>();
  function read(n: Topic, depth: number): Topic {
    if (
      depth > 12 ||
      seen.size >= 500 ||
      typeof n.id !== "string" ||
      !/^[\w-]{1,80}$/.test(n.id) ||
      seen.has(n.id) ||
      typeof n.text !== "string" ||
      !n.text.trim() ||
      Array.from(n.text).length > 100 ||
      (n.children !== undefined && !Array.isArray(n.children))
    )
      throw Error();
    seen.add(n.id);
    return {
      id: n.id,
      text: n.text,
      ...readEvidence(n),
      children: (n.children ?? []).map((c) => read(c, depth + 1)),
    };
  }
  if (
    d.version !== "1.0" ||
    !layouts.includes(d.layout ?? "radial") ||
    !Object.hasOwn(colors, d.theme ?? "teal") ||
    (d.base !== undefined && typeof d.base !== "string")
  )
    throw Error();
  return {
    version: "1.0",
    root: read(d.root, 1),
    layout: d.layout ?? "radial",
    theme: d.theme ?? "teal",
    base: d.base,
  };
}
export function find(n: Topic, id: string): Topic | undefined {
  if (n.id === id) return n;
  for (const c of n.children) {
    const hit = find(c, id);
    if (hit) return hit;
  }
}
export function detach(n: Topic, id: string): Topic | undefined {
  const i = n.children.findIndex((c) => c.id === id);
  if (i >= 0) return n.children.splice(i, 1)[0];
  for (const c of n.children) {
    const hit = detach(c, id);
    if (hit) return hit;
  }
}
export function merge(doc: MapDoc, branch: MapDoc, base: string) {
  const next = structuredClone(doc);
  const target = find(next.root, branch.root.id);
  if (!target || !base || `${base}:${target.id}` !== branch.base) throw Error();
  delete target.sources;
  delete target.contributors;
  Object.assign(target, branch.root);
  return parseMap(JSON.stringify(next));
}

export function markdown(n: Topic, level = 0): string {
  return (
    "  ".repeat(level) +
    "- " +
    n.text.replace(/\s+/g, " ") +
    "\n" +
    n.children.map((c) => markdown(c, level + 1)).join("")
  );
}

type XTopic = {id: string; class: "topic"; title: string; children?: {attached: XTopic[]}};
export function xmind(doc: MapDoc) {
  function convert(n: Topic): XTopic {
    return {
      id: n.id,
      class: "topic",
      title: n.text,
      children: n.children.length ? {attached: n.children.map(convert)} : undefined,
    };
  }
  const id = crypto.randomUUID();
  const rootTopic = {
    ...convert(doc.root),
    structureClass:
      doc.layout === "org"
        ? "org.xmind.ui.org-chart.down"
        : doc.layout === "radial"
          ? "org.xmind.ui.map.unbalanced"
          : "org.xmind.ui.logic.right",
  };
  const json = (o: unknown) => new Uint8Array(strToU8(JSON.stringify(o)));
  return zipSync({
    "content.json": json([{id, class: "sheet", title: doc.root.text, rootTopic}]),
    "metadata.json": json({creator: {name: "Prism"}, activeSheetId: id}),
    "manifest.json": json({"file-entries": {"content.json": {}, "metadata.json": {}}}),
  });
}

export type Box = {node: Topic; x: number; y: number; color: string; parent?: Box; lines: string[]};
export const width = 200;
function wrap(text: string) {
  const lines = [""];
  let length = 0;
  for (const ch of text.replace(/\s+/g, " ")) {
    const size = ch.charCodeAt(0) < 128 ? 9 : 15;
    if (length + size > 172) {
      lines.push("");
      length = 0;
    }
    lines[lines.length - 1] += ch;
    length += size;
  }
  return lines;
}
export function layout(doc: MapDoc, folded: Set<string>) {
  const boxes: Box[] = [];
  const palette = colors[doc.theme];
  const org = doc.layout === "org",
    outline = doc.layout === "outline";
  let cursor = 0;
  function visit(node: Topic, depth: number, side: number, color: string, parent?: Box): Box {
    const lines = wrap(node.text);
    const box: Box = {node, x: depth * (outline ? 34 : 264) * side, y: cursor, color, parent, lines};
    boxes.push(box);
    const start = cursor;
    const children = folded.has(node.id) ? [] : node.children;
    const span = org ? 232 : lines.length * 20 + 46;
    if (outline) cursor += span;
    const split = !depth && doc.layout === "radial" ? Math.ceil(children.length / 2) : 0;
    let right = 0;
    children.forEach((c, i) => {
      if (split && i === split) {
        right = cursor;
        cursor = 0;
      }
      visit(
        c,
        depth + 1,
        split && i >= split ? -1 : side,
        depth ? color : palette[1 + (i % (palette.length - 1))],
        box,
      );
    });
    cursor = Math.max(right, cursor, start + span);
    if (!outline) box.y = (start + cursor - span) / 2;
    if (org) {
      box.x = box.y;
      box.y = depth * 270;
    }
    return box;
  }
  visit(doc.root, 0, 1, palette[0]);
  const min = Math.min(...boxes.map((b) => b.x));
  for (const b of boxes) {
    b.x += 44 - min;
    b.y += 36;
  }
  return {
    boxes,
    w: Math.max(...boxes.map((b) => b.x)) + width + 44,
    h: Math.max(...boxes.map((b) => b.y + height(b))) + 36,
  };
}
export function height(b: Box) {
  return b.lines.length * 20 + 22;
}
export function edge(b: Box, mode: MapDoc["layout"]) {
  const p = b.parent;
  if (!p) return "";
  const x = p.x + width / 2,
    y = p.y + height(p) / 2,
    X = b.x + width / 2,
    Y = b.y + height(b) / 2;
  if (mode === "outline") return `M${p.x + 16} ${y} V${Y} H${X}`;
  if (mode === "org") return `M${x} ${y} V${b.y - 24} H${X} V${Y}`;
  return `M${x} ${y} C${(x + X) / 2} ${y} ${(x + X) / 2} ${Y} ${X} ${Y}`;
}
