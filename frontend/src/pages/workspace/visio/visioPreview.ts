import {strFromU8, unzipSync} from "fflate";

function cell(node: Element, name: string) {
  const value = Array.from(node.children)
    .find((c) => c.localName === "Cell" && c.getAttribute("N") === name)
    ?.getAttribute("V");
  return value && Number.isFinite(Number(value)) ? Number(value) : undefined;
}

export function drawingPages(bytes: Uint8Array) {
  let remaining = 12 * 1024 * 1024;
  const pages = unzipSync(bytes, {
    filter: (entry) => {
      if (entry.name !== "prism/flow.json" && !/^visio\/pages\/page\d+\.xml$/i.test(entry.name)) return false;
      remaining -= entry.originalSize;
      if (remaining < 0) throw new Error();
      return true;
    },
  });
  const names = Object.keys(pages)
    .filter((n) => n !== "prism/flow.json")
    .sort((a, b) => a.localeCompare(b, "en", {numeric: true}));
  if (!names.length || names.length > 100) throw new Error();
  const flows = readFlows(pages["prism/flow.json"]);
  return names.map((name, index) => {
    const flow = flows.length === names.length ? flows[index] : undefined;
    if (flow) return {flow, nodes: [], lines: [], viewBox: ""};
    const xml = new DOMParser().parseFromString(strFromU8(pages[name]), "application/xml");
    if (xml.documentElement.localName !== "PageContents") throw new Error();
    const shapes = Array.from(xml.getElementsByTagNameNS("*", "Shape"));
    if (shapes.length > 2000) throw new Error();
    // Child pins are local to the parent group, measured from its lower left.
    const origins = new Map<Element, number[]>();
    for (const shape of shapes) {
      const group = shape.parentElement?.parentElement;
      const [gx, gy] = (group && origins.get(group)) || [0, 0];
      const width = cell(shape, "Width") ?? 0,
        height = cell(shape, "Height") ?? 0;
      origins.set(shape, [
        gx + (cell(shape, "PinX") ?? 0) - (cell(shape, "LocPinX") ?? width / 2),
        gy + (cell(shape, "PinY") ?? 0) - (cell(shape, "LocPinY") ?? height / 2),
      ]);
    }
    const nodes = shapes.flatMap((shape) => {
      const x = cell(shape, "PinX"),
        y = cell(shape, "PinY");
      const label =
        Array.from(shape.children)
          .find((c) => c.localName === "Text")
          ?.textContent?.trim() ?? "";
      if (x === undefined || y === undefined || cell(shape, "BeginX") !== undefined) return [];
      const width = Math.max(0.1, cell(shape, "Width") ?? 1.5),
        height = Math.max(0.1, cell(shape, "Height") ?? 0.6);
      if (!label && shape.getAttribute("Type") === "Group") return [];
      const [left, bottom] = origins.get(shape) ?? [x, y];
      return [{x: left, y: -bottom - height, width, height, label, id: shape.getAttribute("ID")}];
    });
    const lines = shapes.flatMap((shape) => {
      const x1 = cell(shape, "BeginX"),
        y1 = cell(shape, "BeginY"),
        x2 = cell(shape, "EndX"),
        y2 = cell(shape, "EndY");
      if (x1 === undefined || y1 === undefined || x2 === undefined || y2 === undefined) return [];
      const parent = shape.parentElement?.parentElement;
      const [dx, dy] = (parent && origins.get(parent)) || [0, 0];
      return [{x1: x1 + dx, y1: -y1 - dy, x2: x2 + dx, y2: -y2 - dy, id: shape.getAttribute("ID")}];
    });
    const xs = [...nodes.flatMap((n) => [n.x, n.x + n.width]), ...lines.flatMap((l) => [l.x1, l.x2])];
    const ys = [...nodes.flatMap((n) => [n.y, n.y + n.height]), ...lines.flatMap((l) => [l.y1, l.y2])];
    const left = Math.min(...xs) - 0.25,
      top = Math.min(...ys) - 0.25;
    const viewBox = [left, top, Math.max(...xs) - left + 0.25, Math.max(...ys) - top + 0.25].join(" ");
    return {nodes, lines, viewBox, flow: undefined};
  });
}

export interface DrawingFlow {
  lanes: string[];
  nodes: {id: string; text: string; lane: number; kind?: string}[];
  edges: {from: string; to: string; label?: string}[];
}

function readFlows(data?: Uint8Array): (DrawingFlow | undefined)[] {
  if (!data) return [];
  try {
    const parsed = JSON.parse(strFromU8(data));
    const pages: DrawingFlow[] = Array.isArray(parsed?.pages) ? parsed.pages : [parsed];
    return pages.map((flow) => {
      if (
        !Array.isArray(flow?.lanes) ||
        !flow.lanes.length ||
        flow.lanes.length > 100 ||
        !flow.lanes.every((v) => typeof v === "string") ||
        !Array.isArray(flow.nodes) ||
        !flow.nodes.length ||
        flow.nodes.length > 2000 ||
        !Array.isArray(flow.edges) ||
        flow.edges.length > 4000
      )
        return undefined;
      const ids = new Set(flow.nodes.map((n) => n?.id));
      if (
        ids.size !== flow.nodes.length ||
        !flow.nodes.every(
          (n) =>
            typeof n?.id === "string" &&
            typeof n.text === "string" &&
            Number.isInteger(n.lane) &&
            n.lane >= 1 &&
            n.lane <= flow.lanes.length,
        )
      )
        return undefined;
      if (
        !flow.edges.every(
          (e) => ids.has(e?.from) && ids.has(e.to) && (e.label == null || typeof e.label === "string"),
        )
      )
        return undefined;
      return flow;
    });
  } catch {
    return [];
  }
}
