import {it, expect} from "vitest";
import {unzipSync, zipSync, strFromU8} from "fflate";
const strToU8 = (value: string) => new Uint8Array(new TextEncoder().encode(value));
import {blankWord, openDocx, difference} from "./docxEditing";

function bytes(file: File): Promise<Uint8Array> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = reject;
    reader.readAsArrayBuffer(file);
  });
}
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
