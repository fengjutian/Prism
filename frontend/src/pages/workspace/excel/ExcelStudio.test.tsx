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

import {zipSync, strToU8} from "fflate";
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
it("sends a workbook and the task draft in a new Excel conversation", async () => {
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
  vi.spyOn(client, "fetchArtifactBlob").mockResolvedValue(new Blob([new Uint8Array(data)]));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const click = async (text: string) =>
    act(async () => {
      const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.trim() === text);
      expect(button).toBeTruthy();
      button?.click();
    });
  try {
    await act(async () =>
      root.render(
        <MemoryRouter initialEntries={[{pathname: "/office/excel/d1", state: {excelPrompt: "测试草稿"}}]}>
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
    expect(host.querySelector("textarea")?.value).toBe("测试草稿");
    await click("发送给 Excel 专家");
    expect(send.mock.calls[0][0]?.[0].name).toBe("Report.XLSX");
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
