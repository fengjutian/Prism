import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Routes, Route} from "react-router-dom";
import {it, expect, vi} from "vitest";
import {api} from "../../../api";
import * as client from "../../../api";
import {useChat} from "../../../stores/chat";
import {useUi} from "../../../stores/ui";
import type {Agent, Conversation} from "../../../types";
import {useWorkspace} from "../../../stores/workspace";
import {PreferencesProvider} from "../../../preferences/Preferences";
import ExcelStudio from "./ExcelStudio";
import {TemplateCenter, bounds} from "./ExcelTools";

import {zipSync, strToU8, unzipSync} from "fflate";
import {editWorkbook} from "./workbookEdit";
import {pasteChanges, copyRange} from "./sheetClipboard";
import {columnLabel, coordinate} from "./sheetCoordinates";
import {sheetCalculator} from "./sheetCalculation";
import {workbookPreview} from "./workbookPreview";
const encode = (value: string) => new Uint8Array(strToU8(value));
const data = zipSync({
  "xl/workbook.xml": encode(
    '<workbook xmlns:r="urn:test"><sheets><sheet name="Q1" r:id="r1"/></sheets></workbook>',
  ),
  "xl/_rels/workbook.xml.rels": encode(
    '<Relationships><Relationship Id="r1" Target="/xl/worksheets/sheet1.xml"/></Relationships>',
  ),
  "xl/sharedStrings.xml": encode("<sst><si><t>Total</t></si></sst>"),
  "xl/worksheets/sheet1.xml": encode(
    '<worksheet><sheetData><row r="2"><c r="A2" t="s"><v>0</v></c><c r="C2"><f>SUM(A1:B1)</f><v>12</v></c></row></sheetData></worksheet>',
  ),
});
it("previews sparse cells and formulas without evaluating them", () => {
  const [sheet] = workbookPreview(data);
  expect(sheet.name).toBe("Q1");
  const grid = sheet.read();
  expect(grid.width).toBe(3);
  expect(grid.values[0].cells[0]).toBe("Total");
  expect(grid.values[0].cells[2]).toBe("=SUM(A1:B1)");
  expect(() => workbookPreview(new Uint8Array())).toThrow();
});
it("edits sparse data without turning text into a formula or mutating the input", () => {
  const path = "xl/worksheets/sheet1.xml";
  const cell = {path, address: "B2", numeric: true, value: "15.25"};
  const output = editWorkbook(data, [cell, {...cell, address: "A2", numeric: false, value: "=2+2"}]);
  const row = workbookPreview(output)[0].read().values[0];
  expect(row.cells).toEqual(["=2+2", "15.25", "=SUM(A1:B1)"]);
  expect(row.formats).toEqual(["text", "number", "locked"]);
  expect(workbookPreview(data)[0].read().values[0].cells[0]).toBe("Total");
  expect(() => editWorkbook(data, [{...cell, address: "C2"}])).toThrow();
  expect(() => editWorkbook(data, [{...cell, value: "abc"}])).toThrow();
});
it.each(["sheetProtection", "mergeCells"])("keeps %s sheets read-only", (tag) => {
  const path = "xl/worksheets/sheet1.xml";
  const archive = unzipSync(data);
  archive[path] = encode(
    `<worksheet><sheetData><row r="1"><c r="A1"><v>2</v></c></row></sheetData><${tag}/></worksheet>`,
  );
  const locked = zipSync(archive);
  expect(workbookPreview(locked)[0].read().locked).toBe(true);
  expect(() => editWorkbook(locked, [{path, address: "A1", numeric: true, value: "3"}])).toThrow();
});
it("opens the Excel expert from a template on the empty workbook home", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.spyOn(api, "artifacts").mockResolvedValue({items: [], total: 0, limit: 100, offset: 0});
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <MemoryRouter>
          <PreferencesProvider>
            <ExcelStudio />
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    expect(host.querySelector(".ws-actions")?.textContent).toContain("新建工作簿");
    const empty = host.querySelector('.ws-recent [role="status"]');
    expect(empty?.textContent).toBe("暂无工作簿");
    expect(empty?.querySelector("svg")).toBeTruthy();
    for (const label of ["模板中心", "销售月报"]) {
      const button = Array.from(document.querySelectorAll("button")).find(
        (item) => item.textContent?.trim() === label,
      );
      expect(button).toBeTruthy();
      await act(async () => button?.click());
    }
    expect(document.querySelector("textarea")?.value).toContain("一季度各月销售额");
  } finally {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
it.each([false, true])("sends the chosen workbook with the task draft (edited=%s)", async (edited) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  const file = {
    id: "d1",
    path: "folder/Report.XLSX",
    size_bytes: 100,
    run_id: "run",
    tool_name: "excel.create",
    invocation_id: "call",
    sha256: "1",
    created_at: "2026-12-31T00:00:00Z",
  };
  vi.spyOn(api, "artifact").mockResolvedValue(file);
  vi.spyOn(api, "artifacts").mockResolvedValue({items: [file], total: 1, limit: 100, offset: 0});
  const previous = useWorkspace.getState();
  const chat = useChat.getState();
  const ui = useUi.getState();
  const send = vi.fn(async (_files?: readonly File[]) => true);
  const conversation = {id: "new", agent_id: "writer"} as Conversation;
  useWorkspace.setState({
    agents: [{name: "Excel 专家", id: "writer"} as Agent],
    loading: false,
    addToDock: vi.fn(),
  });
  useChat.setState({
    load: async () => {
      useChat.setState({conversation});
    },
    send,
  });
  const save = vi.spyOn(client, "saveResultBlob").mockResolvedValue(undefined);
  const source = unzipSync(data);
  if (edited) {
    const extra = Array.from(
      {length: 31},
      (_, n) => `<row r="${n + 3}"><c r="AA${n + 3}"><v>${n + 3}</v></c></row>`,
    ).join("");
    const path = "xl/worksheets/sheet1.xml";
    source[path] = encode(
      new TextDecoder()
        .decode(source[path])
        .replace("SUM(A1:B1)", "SUM(A2:B2)")
        .replace("</sheetData>", `${extra}</sheetData>`),
    );
  }
  vi.spyOn(client, "fetchArtifactBlob").mockResolvedValue(new Blob([new Uint8Array(zipSync(source))]));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const click = async (text: string) =>
    act(async () => {
      const button = Array.from(document.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === text,
      );
      expect(button).toBeTruthy();
      button?.click();
    });
  try {
    await act(async () =>
      root.render(
        <MemoryRouter
          initialEntries={[
            {pathname: edited ? "/office/excel/d1" : "/office/excel", state: {excelPrompt: "测试草稿"}},
          ]}
        >
          <PreferencesProvider>
            <Routes>
              <Route path="/office/excel/:workbookId?" element={<ExcelStudio />} />
              <Route path="/chat" element={<div>Chat</div>} />
            </Routes>
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    vi.spyOn(api, "createConversation").mockResolvedValue(conversation);
    if (!edited) {
      expect(host.querySelector(".ws-home .ws-recent h2")?.textContent).toBe("最近的工作簿");
      expect(host.querySelector("textarea")).toBeNull();
      expect(Array.from(host.querySelectorAll("table thead th"), (th) => th.textContent)).toEqual([
        "文件名",
        "创建时间",
        "大小",
        "操作",
      ]);
      expect(host.querySelector("tbody")?.textContent).toContain("Report.XLSX");
      await click("打开");
    }
    expect(host.querySelector("textarea")?.value).toBe("测试草稿");
    if (edited) {
      const target = host.querySelector<HTMLInputElement>('input[aria-label="单元格地址"]');
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(target, "aa32");
        target?.dispatchEvent(new Event("input", {bubbles: true}));
      });
      await click("定位");
      expect(host.querySelector(".xs-cell[data-active=true]")?.textContent).toBe("32");
      expect(host.querySelector<HTMLInputElement>('input[aria-label="单元格值或公式"]')?.value).toBe("32");
      await click("前一组列");
      await click("上一页");
      await click("Total");
      expect(host.querySelector<HTMLInputElement>('input[aria-label="单元格值或公式"]')?.value).toBe("Total");
      await click("编辑选中单元格");
      const input = document.querySelector<HTMLInputElement>('input[aria-label="单元格内容"]');
      expect(input).toBeTruthy();
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "007");
        input?.dispatchEvent(new Event("input", {bubbles: true}));
      });
      await click("应用到副本");
      expect(host.querySelector(".xs-cell")?.textContent).toBe("007");
      await click("撤销修改");
      expect(host.querySelector(".xs-cell")?.textContent).toBe("Total");
      await click("重做修改");
      expect(host.querySelector(".xs-cell")?.textContent).toBe("007");
      await click("显示试算值");
      expect(host.querySelector('[data-calculated="true"]')?.textContent).toBe("0");
      const pasteEvent = new Event("paste", {bubbles: true, cancelable: true});
      Object.defineProperty(pasteEvent, "clipboardData", {value: {getData: () => "ABC\t12"}});
      await act(async () => {
        host.querySelector(".xs-cell")?.dispatchEvent(pasteEvent);
      });
      expect(document.body.textContent).toContain("确认批量粘贴");
      expect(host.querySelector(".xs-cell")?.textContent).toBe("007");
      await click("应用到副本");
      expect(host.querySelector(".xs-cell")?.textContent).toBe("ABC");
      expect(host.querySelectorAll(".xs-cell")[1].textContent).toBe("12");
      expect(host.querySelector('[data-calculated="true"]')?.textContent).toBe("12");
      await click("撤销修改");
      expect(host.querySelector(".xs-cell")?.textContent).toBe("007");
      expect(host.querySelector('[data-calculated="true"]')?.textContent).toBe("0");
      await click("另存 Excel 副本");
      expect(save.mock.calls[0][1]).toBe("Report-edited.xlsx");
    }
    if (!edited) {
      await click("=SUM(A1:B1)");
      expect(host.querySelector(".xs-stats")?.textContent).toContain("公式试算值 0");
      await click("显示试算值");
      expect(host.querySelector('[data-calculated="true"]')?.textContent).toBe("0");
      expect(host.querySelector<HTMLInputElement>('input[aria-label="单元格值或公式"]')?.value).toBe(
        "=SUM(A1:B1)",
      );
      await act(async () => {
        host
          .querySelector(".xs-cell")
          ?.dispatchEvent(new MouseEvent("click", {shiftKey: true, bubbles: true}));
      });
      expect(host.textContent).toContain("Q1!A2:C2");
      expect(host.querySelector(".xs-stats")?.textContent).toContain("非空 2");
      expect(host.querySelector(".xs-stats")?.textContent).toContain("数值 1");
      await click("解释公式");
      expect(host.querySelector("textarea")?.value).toContain("引用范围");
    }
    await click("发送给 Excel 专家");
    if (!edited) {
      expect(useChat.getState().input).toContain("A2:C2");
      expect(useChat.getState().input).toContain("Q1");
      expect(useChat.getState().input).toContain("引用范围");
    }
    expect(send.mock.calls[0][0]?.[0].name).toBe(edited ? "Report-edited.xlsx" : "Report.XLSX");
    if (edited) {
      const copy = send.mock.calls[0][0]?.[0];
      expect(copy).toBe(save.mock.calls[0][0]);
      expect(copy).toBeTruthy();
      if (copy)
        expect(workbookPreview(new Uint8Array(await copy.arrayBuffer()))[0].read().values[0].cells[0]).toBe(
          "007",
        );
    }
    expect(useChat.getState().input).toContain("测试草稿");
    expect(host.textContent).toContain("Chat");
  } finally {
    act(() => root.unmount());
    host.remove();
    useWorkspace.setState(previous);
    useChat.setState(chat);
    useUi.setState(ui);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("normalizes reverse selections and preserves one-cell addresses", () => {
  expect(bounds({sheet: "Q1", anchor: "P3", end: "B21"}).range).toBe("B3:P21");
  expect(bounds({sheet: "Q1", anchor: "A2", end: "A2"}).range).toBe("A2");
});
it("offers distinct workbook briefs in each business category", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const host = document.createElement("div");
  const root = createRoot(host);
  const choose = vi.fn();
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <TemplateCenter choose={choose} />
        </PreferencesProvider>,
      ),
    );
    const buttons = () => Array.from(host.querySelectorAll("button"));
    for (const category of ["财务", "销售", "项目", "人事", "采购", "分析"]) {
      await act(async () =>
        buttons()
          .find((el) => el.textContent === category)
          ?.click(),
      );
      for (const button of buttons().slice(-2)) {
        await act(async () => button.click());
        expect(choose).toHaveBeenLastCalledWith(expect.stringContaining(button.textContent ?? ""));
        expect(choose).toHaveBeenLastCalledWith(expect.stringContaining(".xlsx"));
      }
    }
    expect(new Set(choose.mock.calls.map(([prompt]) => prompt)).size).toBe(12);
  } finally {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  }
});

it("round-trips a rectangular paste across Z/AA and rows 30/31", () => {
  const path = "xl/worksheets/sheet1.xml";
  const archive = unzipSync(data);
  const rows = Array.from(
    {length: 35},
    (_, i) => `<row r="${i + 1}"><c r="A${i + 1}"><v>0</v></c><c r="AB${i + 1}"><v>99</v></c></row>`,
  );
  archive[path] = encode(`<worksheet><sheetData>${rows.join("")}</sheetData></worksheet>`);
  const original = zipSync(archive);
  const grid = workbookPreview(original)[0].read();
  expect(grid.width).toBe(28);
  expect(grid.values).toHaveLength(35);
  const patch = pasteChanges("001\t32\r\n=1+2\t-15.5\r\n", grid, path, "Z30", new Map());
  expect(patch.map((c) => c.address)).toEqual(["Z30", "AA30", "Z31", "AA31"]);
  expect(patch.map((c) => c.numeric)).toEqual([false, true, false, true]);
  const changed = workbookPreview(editWorkbook(original, patch))[0].read();
  expect(changed.values[30].cells.slice(25, 28)).toEqual(["=1+2", "-15.5", "99"]);
  const area = bounds({anchor: "AA31", end: "Z30", sheet: "Q1"});
  expect(area.range).toBe("Z30:AA31");
  expect(copyRange(changed, area, new Map())).toBe("001\t32\n=1+2\t-15.5");
  expect(columnLabel(16383)).toBe("XFD");
  expect(coordinate("XFD1048576")).toEqual({row: 1048576, col: 16383});
  expect(() => coordinate("XFE1")).toThrow();
});
it("rejects a paste as a whole on formula, shape and size errors", () => {
  const [sheet] = workbookPreview(data);
  const grid = sheet.read();
  const paste = (text: string) => pasteChanges(text, grid, sheet.path, "A2", new Map());
  expect(() => paste("a\tb\tc")).toThrow();
  expect(() => paste("a\tb\nc")).toThrow();
  expect(() => paste("a\n".repeat(501))).toThrow();
  expect(paste('"a\tb"\t3')[0].value).toBe("a\tb");
  expect(paste("1\t")[1].value).toBe("");
});

function formulaGrid(formula: string) {
  const archive = unzipSync(data);
  archive["xl/worksheets/sheet1.xml"] = encode(`<worksheet><sheetData>
 <row r="1"><c r="A1"><v>4</v></c><c r="B1"><v>6</v></c><c r="C1" t="inlineStr"><is><t>=1+2</t></is></c></row>
 <row r="2"><c r="A2"><f>SUM($A$1:B1)</f><v>999</v></c><c r="B2"><f>${formula}</f><v>999</v></c></row>
 </sheetData></worksheet>`);
  return workbookPreview(zipSync(archive))[0].read();
}
const formulaCell = {left: 1, right: 1, top: 2, bottom: 2};
it("calculates dependent expressions from edits rather than cached results", () => {
  const grid = formulaGrid("(A2+AVERAGE(A1:C1))*2-10%*B1");
  const calculate = sheetCalculator(grid, new Map());
  expect(calculate(formulaCell)).toMatchObject({ok: true, sum: 29.4});
  const edit = {address: "A1", path: "sheet", value: "10", numeric: true};
  const revised = sheetCalculator(grid, new Map([["A1", edit]]));
  expect(revised(formulaCell)).toMatchObject({ok: true, sum: 47.4});
  expect(revised({left: 0, right: 2, top: 1, bottom: 1})).toMatchObject({
    filled: 3,
    count: 2,
    sum: 16,
    average: 8,
    min: 6,
    max: 10,
  });
});
it.each([
  ["MIN(B1:A1)+MAX($A1:B$1)+COUNT(A1:C1)", 12],
  ["-A1+B1/2", -1],
  ["SUM(C1, A1, 3, B1)", 13],
])("evaluates %s", (formula, expected) => {
  expect(sheetCalculator(formulaGrid(formula), new Map())(formulaCell)).toMatchObject({
    ok: true,
    sum: expected,
  });
});
it.each([
  ["A2/B3", "zero"],
  ["SUM(A1:B2)", "cycle"],
  ["Other!A1", "unsupported"],
  ["IF(A1,1,2)", "unsupported"],
  ["AVERAGE(C1:C3)", "zero"],
  ["SUM(A3:XFD1048576)", "limit"],
])("does not display partial totals for %s", (formula, problem) => {
  expect(sheetCalculator(formulaGrid(formula), new Map())({...formulaCell, left: 0})).toEqual({
    ok: false,
    problem,
  });
});

it("reuses recently opened sheets, preserving rich strings and cell protection", () => {
  const archive = unzipSync(data);
  archive["xl/sharedStrings.xml"] = encode("<sst><si><r><t>A &amp; </t></r><r><t>B</t></r></si></sst>");
  archive["xl/worksheets/sheet1.xml"] = encode(
    '<x:worksheet xmlns:x="urn:sheet"><x:sheetData><x:row r="22"><x:c r="A22" t="s"><x:v>0</x:v></x:c><x:c r="B22" t="inlineStr"><x:is><x:r><x:t>Note</x:t></x:r></x:is></x:c><x:c r="C22"><x:f>A1&amp;B1</x:f><x:v>old</x:v></x:c></x:row></x:sheetData></x:worksheet>',
  );
  const [sheet] = workbookPreview(zipSync(archive));
  const grid = sheet.read();
  expect(sheet.read()).toBe(grid);
  expect(grid.byRow.get(22)?.cells).toEqual(["A & B", "Note", "=A1&B1"]);
  expect(grid.values[0].formats).toEqual(["text", "locked", "locked"]);
});
it("isolates unread worksheets and limits the cache to two recent views", () => {
  const archive = unzipSync(data);
  const ids = [1, 2, 3, 4];
  archive["xl/workbook.xml"] = encode(
    `<workbook xmlns:r="urn:test"><sheets>${ids.map((n) => `<sheet name="Q${n}" r:id="r${n}"/>`).join("")}</sheets></workbook>`,
  );
  archive["xl/_rels/workbook.xml.rels"] = encode(
    `<Relationships>${ids.map((n) => `<Relationship Id="r${n}" Target="worksheets/sheet${n}.xml"/>`).join("")}</Relationships>`,
  );
  for (const n of [2, 3]) archive[`xl/worksheets/sheet${n}.xml`] = archive["xl/worksheets/sheet1.xml"];
  archive["xl/worksheets/sheet4.xml"] = encode("<invalid>");
  const [a, b, c, bad] = workbookPreview(zipSync(archive));
  const first = a.read(),
    second = b.read();
  expect(a.read()).toBe(first);
  c.read();
  expect(a.read()).toBe(first);
  expect(b.read()).not.toBe(second);
  expect(() => bad.read()).toThrow();
});
