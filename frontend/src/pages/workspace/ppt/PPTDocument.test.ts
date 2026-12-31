import {expect, it} from "vitest";
import {buildPPT, readPPT} from "./PPTDocument";

it("exports editable slides with Chinese text in presentation order", async () => {
  const slides = [
    {title: "项目提案", body: "第一行\n第二行", notes: "第一段\n第二段"},
    {title: "Next steps", body: ""},
  ];
  const deck = await buildPPT(slides, 1);
  const bytes = await deck.write({outputType: "arraybuffer"});
  expect(await readPPT(bytes as ArrayBuffer)).toEqual(slides);
});
it("rejects malformed files", async () => {
  await expect(readPPT(new ArrayBuffer(2))).rejects.toThrow();
});
