import {it, expect} from "vitest";
import {unzipSync, zipSync, strFromU8} from "fflate";
const strToU8 = (value: string) => new Uint8Array(new TextEncoder().encode(value));
import {blankWord, openDocx, difference, paintRange, shiftRanges} from "./docxEditing";

function bytes(file: File): Promise<Uint8Array> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = reject;
    reader.readAsArrayBuffer(file);
  });
}
it("renders interleaved tables, inherited styles and explicit page breaks without renumbering edits", async () => {
  const files = unzipSync(await bytes(blankWord("paper.docx")));
  const main = "word/document.xml";
  files[main] = strToU8(
    strFromU8(files[main]).replace(
      "<w:r><w:t/></w:r>",
      '<w:r><w:t>Before</w:t><w:br w:type="page"/></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p><w:pPr><w:pStyle w:val="Chapter"/></w:pPr><w:r><w:rPr><w:b w:val="0"/></w:rPr><w:t>After</w:t></w:r>',
    ),
  );
  files["word/styles.xml"] = strToU8(
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:styleId="Base"><w:rPr><w:sz w:val="36"/><w:b/></w:rPr></w:style><w:style w:styleId="Chapter"><w:basedOn w:val="Base"/><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr></w:style></w:styles>',
  );
  const doc = openDocx(zipSync(files));
  expect(doc.displayRows.map((r) => r.index)).toEqual([0, 2, 1]);
  expect(doc.styles[1]).toMatchObject({size: 18, bold: false, align: "center"});
  expect(doc.startsPage.has(1)).toBe(true);
  expect(doc.endsPage.has(0)).toBe(true);
  const changed = openDocx(doc.pack(new Map([[2, "Updated"]])));
  expect(changed.displayRows.map((r) => r.text)).toEqual(["Before", "Updated", "After"]);
});
it("reads section dimensions and preserves margins on save", async () => {
  const files = unzipSync(await bytes(blankWord("sections.docx")));
  const main = "word/document.xml";
  files[main] = strToU8(
    strFromU8(files[main]).replace(
      "<w:r><w:t/></w:r>",
      '<w:pPr><w:sectPr><w:pgSz w:w="15840" w:h="12240" w:orient="landscape"/><w:pgMar w:top="720" w:left="0" w:right="1440" w:bottom="720"/></w:sectPr></w:pPr><w:r><w:t>Landscape</w:t></w:r></w:p><w:p><w:r><w:t>Portrait</w:t></w:r>',
    ),
  );
  const doc = openDocx(zipSync(files));
  expect(doc.papers[0]).toEqual({width: 15840, height: 12240, top: 720, left: 0, right: 1440, bottom: 720});
  expect(doc.papers[1]).toMatchObject({width: 11906, height: 16838, left: 1417});
  expect(openDocx(doc.pack(new Map([[1, "Edited"]]))).papers).toEqual(doc.papers);
});
it("writes native formatting for each new paragraph and keeps the original unchanged", async () => {
  const source = openDocx(await bytes(blankWord("blank.docx")));
  const copy = source.save(
    new Map([
      [
        0,
        {
          text: "第一段\n第二段",
          format: {family: "宋体", size: 10.5, bold: true, italic: false, align: "center" as const},
        },
      ],
    ]),
    "copy.docx",
  );
  const xml = strFromU8(unzipSync(await bytes(copy))["word/document.xml"]);
  const result = new DOMParser().parseFromString(xml, "application/xml");
  for (const [tag, attr, expected] of [
    ["jc", "val", "center"],
    ["rFonts", "eastAsia", "宋体"],
    ["sz", "val", "21"],
    ["b", "val", "1"],
    ["i", "val", "0"],
  ]) {
    const nodes = Array.from(result.getElementsByTagName("w:" + tag));
    expect(nodes.map((n) => n.getAttribute("w:" + attr))).toEqual([expected, expected]);
  }
  expect(source.rows[0].text).toBe("");
});
it("merges overlapping formats, rebases selections and splits native runs across paragraphs", async () => {
  const doc = openDocx(await bytes(blankWord("test.docx")));
  const text = "甲😀乙\n丙丁";
  const first = paintRange([], 1, 6, {bold: true});
  const both = paintRange(first, 3, 7, {italic: true});
  expect(shiftRanges(first, text, "前" + text)).toEqual([{start: 2, end: 7, style: {bold: true}}]);
  expect(paintRange(both, 1, 7)).toEqual([]);
  const out = doc.save(new Map([[0, {text, format: {}, ranges: both}]]), "out.docx");
  const xml = strFromU8(unzipSync(await bytes(out))["word/document.xml"]);
  const runs = Array.from(
    new DOMParser().parseFromString(xml, "application/xml").getElementsByTagName("w:r"),
  );
  expect(
    runs.map((r) => [
      r.textContent,
      !!r.getElementsByTagName("w:b").length,
      !!r.getElementsByTagName("w:i").length,
    ]),
  ).toEqual([
    ["甲", false, false],
    ["😀", true, false],
    ["乙", true, true],
    ["丙", true, true],
    ["丁", false, true],
  ]);
});
it("creates, edits and reopens a local blank document", async () => {
  const doc = openDocx(await bytes(blankWord("blank.docx")));
  expect(doc.rows).toEqual([{index: 0, text: "", editable: true}]);
  const edited = doc.save(new Map([[0, "  项目 & <2026> ✨ "]]), "copy.docx");
  expect(openDocx(await bytes(edited)).rows[0].text).toBe("  项目 & <2026> ✨ ");
  expect(doc.rows[0].text).toBe("");
});
it("preserves untouched styling, images and table cells and locks complex paragraphs", async () => {
  const files = unzipSync(await bytes(blankWord("blank.docx")));
  const main = "word/document.xml";
  files[main] = strToU8(
    strFromU8(files[main]).replace(
      "<w:r><w:t/></w:r>",
      "<w:r><w:rPr><w:b/></w:rPr><w:t>First half</w:t></w:r><w:r><w:t> and end</w:t></w:r></w:p><w:p><w:r><w:drawing/></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Table</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p><w:ins><w:r><w:t>revision</w:t></w:r></w:ins>",
    ),
  );
  files["word/media/image1.png"] = new Uint8Array([1, 2, 3]);
  const doc = openDocx(zipSync(files));
  expect(doc.rows.map((r) => r.editable)).toEqual([true, false, false, true]);
  expect(doc.rows[3].cell).toMatchObject({table: 1, row: 1, column: 1});
  expect(doc.spans[0]).toEqual([
    {start: 0, end: 10, style: {bold: true}},
    {start: 10, end: 18, style: {}},
  ]);
  const styled = doc.save(
    new Map([
      [0, {text: doc.rows[0].text, format: {}, ranges: paintRange([], 6, 14, {italic: true})}],
      [3, {text: "Table", format: {}, ranges: paintRange([], 0, 1, {bold: true})}],
    ]),
    "styled.docx",
  );
  const styledXml = strFromU8(unzipSync(await bytes(styled))[main]);
  const styledRuns = Array.from(
    new DOMParser().parseFromString(styledXml, "application/xml").getElementsByTagName("w:r"),
  );
  expect(styledRuns.filter((r) => r.getElementsByTagName("w:b").length).map((r) => r.textContent)).toEqual([
    "First ",
    "half",
    "T",
  ]);
  expect(styledRuns.filter((r) => r.getElementsByTagName("w:i").length).map((r) => r.textContent)).toEqual([
    "half",
    " and",
  ]);
  const revised = openDocx(
    await bytes(
      doc.save(
        new Map([
          [0, "First\nSecond"],
          [3, "Cell A\nCell B"],
        ]),
        "new.docx",
      ),
    ),
  );
  expect(revised.rows.map((r) => r.text)).toEqual(["First", "Second", "", "revision", "Cell A", "Cell B"]);
  expect(revised.rows[5].cell?.part).toBe(2);
  const merged = openDocx(
    zipSync({
      ...files,
      [main]: strToU8(
        strFromU8(files[main]).replace("<w:tc>", '<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'),
      ),
    }),
  );
  expect(merged.rows[3].editable).toBe(false);
  expect(() => merged.save(new Map([[3, "overwrite"]]), "bad.docx")).toThrow();
  expect(() => doc.save(new Map([[2, "bad"]]), "bad.docx")).toThrow();
  const output = await bytes(doc.save(new Map([[0, "First part end"]]), "edited.docx"));
  const bundle = unzipSync(output);
  expect(strFromU8(bundle[main])).toContain("w:b");
  expect(strFromU8(bundle[main])).toContain("Table");
  expect(bundle["word/media/image1.png"]).toEqual(files["word/media/image1.png"]);
  expect(openDocx(output).rows[0].text).toBe("First part end");
});
it("refuses tracked documents, malformed archives and tabs", async () => {
  const files = unzipSync(await bytes(blankWord("blank.docx")));
  expect(() => openDocx(new Uint8Array())).toThrow();
  expect(() => openDocx(zipSync(files)).save(new Map([[0, "a\tb"]]), "bad.docx")).toThrow();
  const draft = openDocx(zipSync(files));
  const multi = await bytes(draft.save(new Map([[0, "介绍\n\n总结"]]), "multi.docx"));
  expect(openDocx(multi).rows.map((r) => r.text)).toEqual(["介绍", "", "总结"]);
  files["word/settings.xml"] = strToU8(
    '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:trackRevisions/></w:settings>',
  );
  expect(() => openDocx(zipSync(files))).toThrow();
  expect(difference("x😀y", "x😁y")).toEqual({prefix: "x", removed: "😀", added: "😁", suffix: "y"});
});
