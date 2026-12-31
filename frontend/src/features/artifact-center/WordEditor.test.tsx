import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {blankWord, openDocx} from "./docxEditing";
import {WordEditor} from "./WordEditor";
import {saveResultBlob} from "../../api";

vi.mock("../../preferences/Preferences", () => ({usePreferences: () => ({t: (s: string) => s})}));
vi.mock("../../api", () => ({saveResultBlob: vi.fn()}));

function read(file: File): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = reject;
    reader.readAsArrayBuffer(file);
  });
}

it("previews changes, applies to a copy, undoes, redoes and exports", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const file = blankWord("blank.docx");
  const bytes = await read(file);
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
        <WordEditor source={file} name={file.name} onChange={update} onDirty={dirty} busy={false} />,
      ),
    );
    const input = host.querySelector("textarea")!;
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
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
