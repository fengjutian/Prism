import {describe, expect, it} from "vitest";
import {strFromU8, unzipSync} from "fflate";
import {blank, topic, layout, layouts, markdown, merge, parseMap, xmind} from "./model";

function fixture() {
  const doc = blank("产品");
  doc.root.children.push(topic("市场"), topic("研发"));
  doc.root.children[0].children.push(topic("调研"));
  return doc;
}
describe("mind maps", () => {
  it("round trips JSON and rejects duplicate IDs and excessive depth", () => {
    const doc = fixture();
    expect(parseMap(JSON.stringify(doc))).toEqual(doc);
    doc.root.children.push(doc.root.children[0]);
    expect(() => parseMap(JSON.stringify(doc))).toThrow();
    const deep = blank("root");
    let n = deep.root;
    for (let i = 0; i < 12; i++) {
      const child = topic("x");
      n.children.push(child);
      n = child;
    }
    expect(() => parseMap(JSON.stringify(deep))).toThrow();
  });
  it("merges only the requested branch at its original revision", () => {
    const d = fixture();
    const branch = {...d, root: {...d.root.children[0], text: "销售"}, base: `v1:${d.root.children[0].id}`};
    expect(() => merge(d, {...branch, root: d.root.children[1]}, "v1")).toThrow();
    expect(() => merge(d, branch, "v2")).toThrow();
    const result = merge(d, branch, "v1");
    expect(result.root.children[0].text).toBe("销售");
    expect(result.root.children[1]).toEqual(d.root.children[1]);
    expect(d.root.children[0].text).toBe("市场");
  });
  it.each(layouts)("lays out %s with folding", (mode) => {
    const d = {...fixture(), layout: mode};
    const {boxes} = layout(d, new Set());
    expect(boxes).toHaveLength(4);
    expect(new Set(boxes.map((b) => [b.x, b.y].join(","))).size).toBe(4);
    expect(layout(d, new Set([d.root.children[0].id])).boxes).toHaveLength(3);
  });
  it("exports the hierarchy to Markdown and XMind", () => {
    const d = fixture();
    expect(markdown(d.root)).toBe("- 产品\n  - 市场\n    - 调研\n  - 研发\n");
    const files = unzipSync(xmind(d));
    const [sheet] = JSON.parse(strFromU8(files["content.json"]));
    expect(sheet.rootTopic.children.attached[0].children.attached[0].title).toBe("调研");
    expect(JSON.parse(strFromU8(files["metadata.json"])).activeSheetId).toBe(sheet.id);
  });
});
