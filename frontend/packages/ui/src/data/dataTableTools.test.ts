import {describe, expect, it} from "vitest";
import {dataToCsv, dataToExcelHtml} from "./dataTableTools";

describe("DataTable export adapters", () => {
  it("escapes CSV values and preserves columns", () => {
    expect(dataToCsv([{name: 'Ada "A"', note: "a,b"}])).toBe('"name","note"\r\n"Ada ""A""","a,b"');
  });

  it("escapes spreadsheet HTML", () => {
    const output = dataToExcelHtml([{name: "<Ada> & team"}]);
    expect(output).toContain("&lt;Ada&gt; &amp; team");
    expect(output).not.toContain("<Ada>");
  });
});
