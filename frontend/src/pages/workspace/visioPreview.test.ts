import {strToU8, zipSync} from "fflate";
import {expect, it} from "vitest";
import {drawingPages} from "./visioPreview";

// Keep encoded bytes in the same realm as fflate under jsdom.
const encode = (xml: string) => Uint8Array.from(strToU8(xml));

it("reads numbered Visio pages, Unicode labels and connector coordinates", () => {
  const page = (label: string) =>
    encode(`<PageContents xmlns="http://schemas.microsoft.com/office/visio/2012/main"><Shapes>
<Shape ID="1"><Cell N="PinX" V="3"/><Cell N="PinY" V="4"/><Cell N="Width" V="2"/><Cell N="Height" V="1"/><Text><cp IX="0"/>${label}</Text></Shape>
<Shape ID="2"><Cell N="BeginX" V="4"/><Cell N="BeginY" V="4"/><Cell N="EndX" V="6"/><Cell N="EndY" V="2"/></Shape>
</Shapes></PageContents>`);
  const pages = drawingPages(
    zipSync({
      "visio/pages/page10.xml": page("结束"),
      "visio/pages/page2.xml": page("审批"),
      "visio/pages/pages.xml": encode("<Pages/>"),
    }),
  );
  expect(pages.map((p) => p.nodes[0].label)).toEqual(["审批", "结束"]);
  expect(pages[0].nodes[0]).toMatchObject({x: 2, y: -4.5});
  expect(pages[0].lines[0]).toMatchObject({x1: 4, y1: -4, x2: 6, y2: -2});
});
it("rejects broken drawings and non-Visio archives", () => {
  expect(() => drawingPages(zipSync({"visio/pages/page1.xml": encode("<broken>")}))).toThrow();
  expect(() => drawingPages(zipSync({"word/document.xml": encode("<doc/>")}))).toThrow();
});

it("uses embedded swimlanes before drawing native container shapes", () => {
  const flow = {
    lanes: ["员工", "主管"],
    nodes: [
      {id: "a", text: "提交", lane: 1},
      {id: "b", text: "审批", lane: 2},
    ],
    edges: [{from: "a", to: "b", label: "申请"}],
  };
  const [page] = drawingPages(
    zipSync({
      "prism/flow.json": encode(JSON.stringify({pages: [flow]})),
      "visio/pages/page1.xml": encode("<PageContents/>"),
    }),
  );
  expect(page.flow).toEqual(flow);
});
it("translates child pins and ignores empty group wrappers when metadata is invalid", () => {
  const [page] = drawingPages(
    zipSync({
      "prism/flow.json": encode("invalid"),
      "visio/pages/page1.xml": encode(
        `<PageContents><Shapes><Shape ID="1" Type="Group"><Cell N="PinX" V="7"/><Cell N="PinY" V="8"/><Cell N="Width" V="4"/><Cell N="Height" V="4"/><Shapes><Shape ID="2"><Cell N="PinX" V="1"/><Cell N="PinY" V="1"/><Cell N="Width" V="2"/><Cell N="Height" V="1"/><Text>审批</Text></Shape></Shapes></Shape></Shapes></PageContents>`,
      ),
    }),
  );
  expect(page.nodes).toHaveLength(1);
  expect(page.nodes[0]).toMatchObject({x: 5, y: -7.5});
});
