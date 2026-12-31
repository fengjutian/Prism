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
