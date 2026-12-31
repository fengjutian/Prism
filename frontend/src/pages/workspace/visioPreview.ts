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
      if (!/^visio\/pages\/page\d+\.xml$/i.test(entry.name)) return false;
      remaining -= entry.originalSize;
      if (remaining < 0) throw new Error();
      return true;
    },
  });
  const names = Object.keys(pages).sort((a, b) => a.localeCompare(b, "en", {numeric: true}));
  if (!names.length || names.length > 100) throw new Error();
  return names.map((name) => {
    const xml = new DOMParser().parseFromString(strFromU8(pages[name]), "application/xml");
    if (xml.documentElement.localName !== "PageContents") throw new Error();
    const shapes = Array.from(xml.getElementsByTagNameNS("*", "Shape"));
    if (shapes.length > 2000) throw new Error();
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
      return [{x: x - width / 2, y: -y - height / 2, width, height, label, id: shape.getAttribute("ID")}];
    });
    const lines = shapes.flatMap((shape) => {
      const x1 = cell(shape, "BeginX"),
        y1 = cell(shape, "BeginY"),
        x2 = cell(shape, "EndX"),
        y2 = cell(shape, "EndY");
      if (x1 === undefined || y1 === undefined || x2 === undefined || y2 === undefined) return [];
      return [{x1, y1: -y1, x2, y2: -y2, id: shape.getAttribute("ID")}];
    });
    const xs = [...nodes.flatMap((n) => [n.x, n.x + n.width]), ...lines.flatMap((l) => [l.x1, l.x2])];
    const ys = [...nodes.flatMap((n) => [n.y, n.y + n.height]), ...lines.flatMap((l) => [l.y1, l.y2])];
    const left = Math.min(...xs) - 0.25,
      top = Math.min(...ys) - 0.25;
    const viewBox = [left, top, Math.max(...xs) - left + 0.25, Math.max(...ys) - top + 0.25].join(" ");
    return {nodes, lines, viewBox};
  });
}
