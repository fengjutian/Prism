// @vitest-environment node
import {it, expect} from "vitest";
import ExcelJS from "exceljs";
import {strFromU8, unzipSync} from "fflate";
import {crossTable} from "./gridMetrics";
import {pivotFile} from "./gridPivot";

const rows = [
  ["Area", "Kind", "Net & tax"],
  ["East", "A", 10],
  ["West", "B", 20],
  ["East", "B", 0],
  ["East", "C", ""],
];
async function generate(operation: string, column: number) {
  const options = {row: 0, column, value: 2, filter: 0, match: "east", operation};
  const {table, records} = crossTable(rows, options, "Total");
  const file = await pivotFile({
    ...options,
    table,
    records,
    kind: "pivot",
    headers: rows[0],
    caption: operation,
    dataSheet: "Source data",
    pivotSheet: "PivotTable",
  });
  const bytes = await file.arrayBuffer();
  const parts = unzipSync(new Uint8Array(bytes));
  const xml = (name: string) => strFromU8(parts[`xl/${name}`]);
  return {bytes, xml};
}
it("exports only contributing detail rows and links the pivot to a refreshable cache", async () => {
  const {bytes, xml} = await generate("sum", 1);
  const book = new ExcelJS.Workbook();
  await book.xlsx.load(bytes);
  const data = book.worksheets[1];
  expect(data.rowCount).toBe(3);
  expect(data.getCell("C3").value).toBe(0);
  expect(data.getCell("A3").value).toBe("East");
  expect(xml("workbook.xml")).toContain('pivotCache cacheId="1"');
  expect(xml("worksheets/_rels/sheet1.xml.rels")).toContain("pivotTables/pivotTable1.xml");
  expect(xml("pivotTables/_rels/pivotTable1.xml.rels")).toContain("pivotCache/pivotCacheDefinition1.xml");
  const cache = xml("pivotCache/pivotCacheDefinition1.xml");
  expect(cache).toContain('ref="A1:C3" sheet="Source data"');
  expect(cache).toContain('minValue="0" maxValue="10"');
  expect(cache).toContain('name="Net &amp; tax"');
  expect(cache).not.toContain("West");
  expect(xml("pivotCache/pivotCacheRecords1.xml")).toContain('count="2"');
  expect(xml("pivotTables/pivotTable1.xml")).toContain('axis="axisCol"');
});
it.each(["avg", "min", "max", "count"])("preserves %s without column grouping", async (operation) => {
  const {xml} = await generate(operation, -1);
  const pivot = xml("pivotTables/pivotTable1.xml");
  expect(pivot).toContain(`subtotal="${operation === "avg" ? "average" : operation}"`);
  expect(pivot).not.toContain("axisCol");
  expect(pivot).toContain("axisRow");
});
