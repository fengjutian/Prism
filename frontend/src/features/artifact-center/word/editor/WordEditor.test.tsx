import {act} from "react";
import {unzipSync, zipSync, strFromU8} from "fflate";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {blankWord, openDocx} from "../document/docxEditing";
import {WordEditor} from "./WordEditor";
import {saveResultBlob} from "../../../../api";

vi.mock("../../../../preferences/Preferences", () => ({usePreferences: () => ({t: (s: string) => s})}));
vi.mock("../../../../api", () => ({
  saveResultBlob: vi.fn(),
  api: {
    createConversation: async () => ({id: "rewrite"}),
    sendMessage: async () => ({assistant_message: {content: "修改"}}),
  },
}));

function read(file: File): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = reject;
    reader.readAsArrayBuffer(file);
  });
}

it("turns a whole table row onto the next sheet and edits the first cell", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    const file = blankWord("grid.docx");
    const files = unzipSync(new Uint8Array(await read(file)));
    const main = "word/document.xml";
    const table =
      '<w:tbl><w:tblGrid><w:gridCol w:w="1200"/><w:gridCol w:w="1800"/></w:tblGrid><w:tr>' +
      ["Left", "Right"].map((s) => "<w:tc><w:p><w:r><w:t>" + s + "</w:t></w:r></w:p></w:tc>").join("") +
      "</w:tr></w:tbl>";
    const xml = strFromU8(files[main])
      .replace("<w:t/>", '<w:t>Intro</w:t><w:br w:type="page"/>')
      .replace("<w:sectPr>", table + "<w:sectPr>");
    files[main] = new Uint8Array(new TextEncoder().encode(xml));
    Object.defineProperty(file, "arrayBuffer", {value: async () => zipSync(files).buffer});
    await act(async () =>
      root.render(
        <WordEditor source={file} name={file.name} onChange={vi.fn()} onDirty={vi.fn()} busy={false} />,
      ),
    );
    const click = async (label: string) =>
      act(async () => {
        const btn = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
        expect(btn).toBeTruthy();
        btn?.click();
      });
    await click("模拟纸张编辑");
    expect(host.querySelector("aside")?.textContent).not.toContain("Right");
    await click("下一页");
    expect(host.querySelector<HTMLTextAreaElement>("aside textarea")?.value).toBe("Left");
    expect(host.querySelector("aside")?.textContent).toContain("Right");
    await click("Right");
    expect(host.querySelector<HTMLTextAreaElement>("aside textarea")?.value).toBe("Right");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});

it("previews changes, applies to a copy, undoes, redoes and exports", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const file = blankWord("blank.docx");
  const bytes = await read(file);
  const recovery = openDocx(new Uint8Array(bytes)).save(new Map([[0, "Recovered"]]), "copy.docx");
  const recoveredBytes = await read(recovery);
  Object.defineProperty(recovery, "arrayBuffer", {value: async () => recoveredBytes});
  Object.defineProperty(file, "arrayBuffer", {value: async () => bytes});
  const update = vi.fn();
  const dirty = vi.fn();
  const click = async (label: string) =>
    act(async () => {
      const button = [...host.querySelectorAll("button")].find((el) => el.textContent === label);
      expect(button).toBeTruthy();
      button?.click();
    });
  try {
    await act(async () =>
      root.render(
        <WordEditor
          source={file}
          expert="word"
          recovery={recovery}
          name={file.name}
          onChange={update}
          onDirty={dirty}
          busy={false}
        />,
      ),
    );
    await click("恢复修改稿");
    expect(host.querySelector("textarea")?.value).toBe("Recovered");
    await click("撤销");
    expect(update).toHaveBeenLastCalledWith(undefined);
    await click("重做");
    expect(host.querySelector("textarea")?.value).toBe("Recovered");
    await click("撤销");
    update.mockClear();
    let input = host.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(input, "标题草稿");
      input.dispatchEvent(new Event("input", {bubbles: true}));
    });
    expect(host.querySelector("ins")?.textContent).toBe("标题草稿");
    expect(dirty).toHaveBeenLastCalledWith(true);
    expect(update).not.toHaveBeenCalled();
    await click("应用到副本");
    const bold = host.querySelector<HTMLButtonElement>('button[aria-label="加粗"]')!;
    await act(async () => bold.click());
    expect(bold.getAttribute("aria-pressed")).toBe("true");
    await click("应用到副本");
    await click("撤销");
    expect(bold.getAttribute("aria-pressed")).toBe("mixed");
    await click("重做");
    expect(bold.getAttribute("aria-pressed")).toBe("true");
    expect(input.style.fontWeight).toBe("bold");
    await click("撤销");
    expect(input.style.fontWeight).toBe("");
    const warning = new Event("beforeunload", {cancelable: true});
    window.dispatchEvent(warning);
    expect(warning.defaultPrevented).toBe(true);
    await click("仅看修改");
    expect(host.querySelector("ins")?.textContent).toBe("标题草稿");
    expect(dirty).toHaveBeenLastCalledWith(false);
    await click("撤销");
    expect(input.value).toBe("");
    expect(update).toHaveBeenLastCalledWith(undefined);
    await click("重做");
    expect(input.value).toBe("标题草稿");
    await click("另存副本");
    const savedEvent = new Event("beforeunload", {cancelable: true});
    window.dispatchEvent(savedEvent);
    expect(savedEvent.defaultPrevented).toBe(false);
    const saved = vi.mocked(saveResultBlob).mock.calls[0][0] as File;
    expect(openDocx(new Uint8Array(await read(saved))).rows[0].text).toBe("标题草稿");
    expect(openDocx(new Uint8Array(bytes)).rows[0].text).toBe("");
    await act(async () => {
      input.focus();
      input.setSelectionRange(1, 3);
      document.dispatchEvent(new Event("selectionchange"));
    });
    expect(host.textContent).toContain("切换到整段");
    await act(async () => bold.click());
    expect(host.textContent).toContain("局部格式预览");
    await click("应用到副本");
    expect(input.style.fontWeight).toBe("");
    await click("撤销");
    expect(host.textContent).not.toContain("局部格式预览");
    await click("模拟纸张编辑");
    const inline = host.querySelector<HTMLTextAreaElement>(".ws-paper textarea")!;
    expect(inline.value).toBe("标题草稿");
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(
        inline,
        "标题草稿！",
      );
      inline.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await click("返回段落列表");
    input = host.querySelector("textarea")!;
    expect(input.value).toBe("标题草稿！");
    await act(async () => {
      input.focus();
      input.setSelectionRange(1, 3);
      document.dispatchEvent(new Event("selectionchange"));
    });
    await act(async () => {
      input.dispatchEvent(new MouseEvent("mouseup", {bubbles: true}));
    });
    expect(host.textContent).toContain("切换到整段");
    await click("AI 改写选区或当前段");
    expect(input.value).toBe("标题草稿！");
    await click("采用到草稿");
    expect(input.value).toBe("标修改稿！");
    await click("深度写作（三步）");
    expect(input.value).toBe("标修改稿！");
    await click("采用到草稿");
    expect(input.value).toBe("修改");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
