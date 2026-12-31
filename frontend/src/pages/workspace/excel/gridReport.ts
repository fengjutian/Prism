import {strToU8, zipSync} from "fflate";
import type {Matrix} from "./gridAnalysis";

const office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const packageNs = "http://schemas.openxmlformats.org/package/2006/relationships";
const docType = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
function paragraph(text: string, bold = false) {
  const escaped = text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  return `<w:p><w:r><w:rPr>${bold ? "<w:b/><w:sz w:val='30'/>" : ""}</w:rPr><w:t>${escaped}</w:t></w:r></w:p>`;
}
export function wordSummary(png: Uint8Array, title: string, summary: string, rows: Matrix) {
  const bytes = zipSync({
    "[Content_Types].xml": strToU8(
      `<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="${docType}.main+xml"/></Types>`,
    ),
    "_rels/.rels": strToU8(
      `<Relationships xmlns="${packageNs}"><Relationship Id="rId1" Type="${office}/officeDocument" Target="word/document.xml"/></Relationships>`,
    ),
    "word/_rels/document.xml.rels": strToU8(
      `<Relationships xmlns="${packageNs}"><Relationship Id="rId1" Type="${office}/image" Target="media/chart.png"/></Relationships>`,
    ),
    "word/media/chart.png": png,
    "word/document.xml":
      strToU8(`<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="${office}" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>
${paragraph(title, true)}${paragraph(summary)}
<w:p><w:r><w:drawing><wp:inline><wp:extent cx="4200000" cy="4000000"/><wp:docPr id="1" name="Excel"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="1" name="chart.png"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rId1"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="4200000" cy="4000000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>
${rows.map((row) => paragraph(row.slice(0, 2).join("    "))).join("")}
</w:body></w:document>`),
  });
  return new Blob([new Uint8Array(bytes)], {type: docType});
}
