import {describe, expect, it, vi} from "vitest";
import {dataToCsv, dataToExcelHtml, downloadText} from "./dataTableTools";

describe("DataTable export adapters", () => {
  it("escapes CSV values and preserves columns", () => {
    expect(dataToCsv([{name: 'Ada "A"', note: "a,b"}])).toBe('"name","note"\r\n"Ada ""A""","a,b"');
  });

  it("escapes spreadsheet HTML", () => {
    const output = dataToExcelHtml([{name: "<Ada> & team"}]);
    expect(output).toContain("&lt;Ada&gt; &amp; team");
    expect(output).not.toContain("<Ada>");
  });

  it("downloads arbitrary text through a temporary link", () => {
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:graph");
    const revokeObjectURL = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const link = {href: "", download: "", click: vi.fn()};
    const createElement = vi
      .spyOn(document, "createElement")
      .mockReturnValue(link as unknown as HTMLElement);
    downloadText('{"nodes": []}', "graph.json", "application/json");
    expect(link.download).toBe("graph.json");
    expect(link.click).toHaveBeenCalledOnce();
    expect(createObjectURL).toHaveBeenCalled();
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:graph");
    createElement.mockRestore();
    createObjectURL.mockRestore();
    revokeObjectURL.mockRestore();
  });
});
