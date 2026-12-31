import {it, expect} from "vitest";
import {unzipSync, zipSync, strFromU8} from "fflate";
import {blankWord, openDocx} from "./docxEditing";
const encode = (s: string) => new Uint8Array(new TextEncoder().encode(s));
const main = "word/document.xml";
async function fixture(body: string) {
  const data = await new Promise<Uint8Array>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = reject;
    reader.readAsArrayBuffer(blankWord("sample.docx"));
  });
  const files = unzipSync(data);
  files[main] = encode(strFromU8(files[main]).replace("<w:r><w:t/></w:r>", "</w:p>" + body + "<w:p>"));
  return files;
}
const table =
  '<w:tbl><w:tblGrid><w:gridCol w:w="1200"/><w:gridCol w:w="1800"/></w:tblGrid><w:tr>' +
  ["Left", "Right"].map((s) => "<w:tc><w:p><w:r><w:t>" + s + "</w:t></w:r></w:p></w:tc>").join("") +
  "</w:tr></w:tbl>";
it("round trips row and column changes with text edits", async () => {
  const doc = openDocx(zipSync(await fixture(table)));
  expect(doc.objects.widths).toEqual([[1200, 1800]]);
  const col = {kind: "column", table: 0, at: 0, remove: false} as const;
  const row = {...col, kind: "row"} as const;
  const added = openDocx(doc.pack(new Map([[doc.rows.findIndex((r) => r.text === "Left"), "Changed"]]), col));
  expect(added.objects.tables[0].columns).toBe(3);
  expect(added.rows.map((r) => r.text).filter(Boolean)).toEqual(["Changed", "Right"]);
  const more = openDocx(added.pack(new Map(), row));
  expect(more.objects.tables[0].rows).toBe(2);
  const less = openDocx(more.pack(new Map(), {...row, remove: true, at: 1}));
  expect(() => less.pack(new Map(), {...row, remove: true})).toThrow();
  expect(openDocx(less.pack(new Map(), {...col, remove: true, at: 1})).objects.tables).toEqual(
    doc.objects.tables,
  );
  const merged = openDocx(
    zipSync(await fixture(table.replace("<w:tc>", "<w:tc><w:tcPr><w:vMerge/></w:tcPr>"))),
  );
  expect(() => merged.pack(new Map(), col)).toThrow();
});
it("fits images without changing the source and rejects shared images", async () => {
  const r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
  const picture = `<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="${r}"><wp:extent cx="400" cy="200"/><a:blip r:embed="rId1"/></wp:inline></w:drawing></w:r></w:p>`;
  const files = await fixture(picture);
  files["word/_rels/document.xml.rels"] = encode(
    `<Relationships><Relationship Id="rId1" Type="${r}/image" Target="media/image1.png"/></Relationships>`,
  );
  const path = "word/media/image1.png";
  files[path] = new Uint8Array([1]);
  const doc = openDocx(zipSync(files));
  const action = {
    kind: "picture",
    index: 0,
    width: 100,
    height: 100,
    file: new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 9]),
  } as const;
  const packed = doc.pack(new Map(), action);
  const out = unzipSync(packed);
  expect(doc.objects.pictures[0].position).toEqual({paragraph: 1, offset: 0});
  const updated = openDocx(packed);
  expect(updated.objects.pictures[0].width).toBe(updated.objects.pictures[0].height);
  expect(strFromU8(out[main])).toContain('cx="200"');
  expect(Array.from(out[path])).toEqual(Array.from(action.file));
  expect(unzipSync(doc.pack(new Map()))[path][0]).toBe(1);
  expect(() => doc.pack(new Map(), {...action, file: new Uint8Array([255, 216, 255])})).toThrow();
  files[main] = (await fixture(picture + picture))[main];
  const mixed = await fixture(
    picture
      .replace("<w:drawing>", "<w:t>前文</w:t><w:drawing>")
      .replace("</w:drawing>", "</w:drawing><w:t>后文</w:t>"),
  );
  expect(openDocx(zipSync({...files, [main]: mixed[main]})).objects.pictures[0].position?.offset).toBe(2);
  const shared = openDocx(zipSync(files)).objects.pictures;
  expect(shared[0].blob).toBe(shared[1].blob);
  expect(shared.map((p) => p.position?.paragraph)).toEqual([1, 2]);
  expect(() => openDocx(zipSync(files)).pack(new Map(), action)).toThrow();
});
