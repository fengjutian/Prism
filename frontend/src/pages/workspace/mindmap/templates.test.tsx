import {act, type ReactNode} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {translatorFor} from "../../../preferences/translator";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent} from "../../../types";
import {blank, parseMap, topic} from "./model";
import {buildTemplate, mapTemplates} from "./templates";
import {TemplateCenter} from "./TemplateCenter";
import {OfficeTransfer} from "./OfficeTransfer";

it.each(["zh-CN", "en"] as const)("builds 30 valid templates in %s with optional examples", (language) => {
  const catalog = mapTemplates(translatorFor(language));
  expect(new Set(catalog.map((t) => t.id)).size).toBe(30);
  expect(new Set(catalog.map((t) => t.category)).size).toBe(6);
  for (const template of catalog) {
    if (language === "en") expect(JSON.stringify(template)).not.toMatch(/[\u4e00-\u9fff]/);
    const doc = buildTemplate(template, "", true);
    expect(parseMap(JSON.stringify(doc))).toEqual(doc);
    expect(doc.root.children.every((n) => n.children.length === 1)).toBe(true);
    const other = buildTemplate(template, " Custom ", false);
    expect(other.root.text).toBe("Custom");
    expect(other.root.id).not.toBe(doc.root.id);
    expect(other.root.children.every((n) => !n.children.length)).toBe(true);
  }
});
async function panel(ui: ReactNode, test: () => Promise<void>) {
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
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryRouter>{ui}</MemoryRouter>
        </PreferencesProvider>,
      ),
    );
    await test();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
}
async function click(name: string) {
  const button = Array.from(document.querySelectorAll("button")).find((el) =>
    el.textContent?.startsWith(name),
  );
  expect(button, name).toBeDefined();
  await act(async () => button?.click());
}

it("previews templates and fills the prompt only on confirmation", async () => {
  const apply = vi.fn();
  await panel(<TemplateCenter apply={apply} />, async () => {
    await click("导图模板");
    await click("项目管理");
    await click("WBS 工作分解");
    expect(apply).not.toHaveBeenCalled();
    const preview = document.querySelector(".mm-sample svg");
    expect(preview?.textContent).toContain("范围清单");
    expect(preview?.getAttribute("viewBox")).toBe(
      `0 0 ${preview?.getAttribute("width")} ${preview?.getAttribute("height")}`,
    );
    await click("使用此模板");
    expect(apply.mock.calls[0][0].root.text).toBe("WBS 工作分解");
    expect(apply.mock.calls[0][1]).toContain("范围清单");
  });
});
it.each([
  ["Word", "Word 专家", ".docx"],
  ["PPT", "PPT 专家", ".pptx"],
  ["Excel", "Excel 专家", ".xlsx"],
  ["Visio", "Visio 制图专家", ".vsdx"],
])("prepares a %s draft containing only the selected branch", async (app, name, ext) => {
  const chat = useChat.getState(),
    workspace = useWorkspace.getState();
  const setActive = vi.fn();
  useWorkspace.setState({agents: [{id: "expert", name} as Agent], addToDock: vi.fn(), setActive});
  useChat.setState({pendingPrompt: ""});
  const doc = blank("Private root");
  const branch = topic("Included");
  doc.root.children.push(branch, topic("Private sibling"));
  try {
    await panel(<OfficeTransfer root={doc.root} selected={branch} />, async () => {
      await click("转交办公专家");
      await click(app);
      expect(useChat.getState().pendingPrompt).toBe("");
      await click("打开对话草稿");
      expect(setActive).toHaveBeenCalledWith("expert");
      const prompt = useChat.getState().pendingPrompt;
      expect(prompt).toContain(ext);
      expect(prompt).toContain("Included");
      expect(prompt).not.toContain("Private");
    });
  } finally {
    useWorkspace.setState(workspace);
    useChat.setState(chat);
  }
});
