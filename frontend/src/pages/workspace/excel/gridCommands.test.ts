// @vitest-environment node
import {expect, it} from "vitest";
import {strFromU8, unzipSync} from "fflate";
import {commandPreview} from "./gridCommands";
import {tableRows} from "./gridImport";
import {wordSummary} from "./gridReport";

it("previews an explicit key and rejects ambiguous edits", () => {
  const rows = [
    ["a", "b"],
    [1, 2],
    [2, 2],
  ];
  const result = commandPreview("按第 2 列去重", rows, 0, 1);
  expect(result.output).toEqual(rows.slice(0, 2));
  expect(result.diff).toHaveLength(3);
  expect(() => commandPreview("去重并脱敏", rows, 0, 1)).toThrow();
  expect(commandPreview("mask column 2", rows, 0, 1).output[1]).toEqual([1, "***"]);
});
it("orders PDF text runs by baseline and position", () => {
  expect(
    tableRows([
      {text: "b", x: 23, y: 12},
      {text: "a", x: 2, y: 11},
      {text: "c", x: 2, y: 3},
    ]),
  ).toEqual([["a", "b"], ["c"]]);
});
it("escapes report data and packages the chart with a relationship", async () => {
  const report = wordSummary(new Uint8Array([1, 2]), "a & b", "total", [["<x>", 42]]);
  const files = unzipSync(new Uint8Array(await report.arrayBuffer()));
  expect(strFromU8(files["word/document.xml"])).toContain("&lt;x&gt;");
  expect(strFromU8(files["word/_rels/document.xml.rels"])).toContain("media/chart.png");
  expect(files["word/media/chart.png"]).toHaveLength(2);
});
