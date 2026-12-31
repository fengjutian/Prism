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
import {WordStudio} from "./WordStudio";

vi.mock("../../../features/artifact-center/word/preview/WordPreview", () => ({
  WordPreview: ({filename}: {filename: string}) => <div data-testid="preview">{filename}</div>,
}));

it.each([true, false])("keeps the DOCX draft and respects the chat send result (%s)", async (success) => {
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
    path: "folder/Report.DOCX",
    size_bytes: 100,
    run_id: "run",
    tool_name: "word.create",
    invocation_id: "call",
    sha256: "1",
    created_at: "2026-12-31T00:00:00Z",
  };
  const list = vi
    .spyOn(api, "artifacts")
    .mockImplementation(async (params) => ({
      items: params?.offset ? [{...file, id: "last", path: "Last.docx"}] : [file],
      offset: params?.offset ?? 0,
      limit: 10,
      total: 11,
    }))
    .mockResolvedValueOnce({
      items: [file, {...file, id: "d2", path: "private.txt"}],
      offset: 0,
      limit: 10,
      total: 11,
    });
  vi.spyOn(api, "artifact").mockResolvedValue(file);
  const create = vi.spyOn(api, "createConversation").mockRejectedValue(new Error("unexpected"));
  const previous = useWorkspace.getState();
  const chat = useChat.getState();
  const ui = useUi.getState();
  const send = vi.fn(async (_files?: readonly File[]) => {
    if (!success) useUi.getState().setError("Attachment could not be parsed");
    return success;
  });
  const conversation = {id: "new", agent_id: "writer"} as Conversation;
  useWorkspace.setState({
    agents: [{name: "Word 专家", id: "writer"} as Agent],
    loading: false,
    addToDock: vi.fn(),
  });
  useChat.setState({
    load: async () => {
      useChat.setState({conversation});
    },
    send,
  });
  vi.spyOn(client, "fetchArtifactBlob").mockResolvedValue(new Blob(["sample"]));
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
        <MemoryRouter initialEntries={[{pathname: "/office/word", state: {wordPrompt: "测试草稿"}}]}>
          <PreferencesProvider>
            <Routes>
              <Route path="/office/word/:documentId?" element={<WordStudio />} />
              <Route path="/chat" element={<div>chat</div>} />
            </Routes>
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    expect(host.querySelector("textarea")?.value).toBe("测试草稿");
    await click("返回工作台");
    expect(host.querySelector(".ws-launch, .ws-compose, .ws-write, .ws-templates")).toBeNull();
    expect(host.textContent).toContain("最近文档");
    expect(host.textContent).toContain("Report.DOCX");
    expect(host.textContent).not.toContain("private.txt");
    await click("新建文档");
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.querySelector('input[aria-label="文档名称"]')).toBeTruthy();
    const dialogClick = async (text: string) => {
      const button = Array.from(document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')).find(
        (b) => b.textContent?.trim() === text,
      );
      expect(button).toBeTruthy();
      await act(async () => button?.click());
    };
    await dialogClick("AI 写作");
    expect(dialog?.querySelector("textarea")?.value).toBe("测试草稿");
    await dialogClick("模板中心");
    await dialogClick("经营与人事");
    await dialogClick("培训计划");
    expect(dialog?.querySelector("textarea")?.value).toContain("评分标准");
    await dialogClick("常用模板");
    await dialogClick("投标书");
    expect(dialog?.querySelector("textarea")?.value).toContain("投标");
    await dialogClick("导入文档");
    expect(dialog?.querySelector('input[type="file"]')?.getAttribute("accept")).toBe(".docx");
    await dialogClick("AI 写作");
    expect(dialog?.querySelector("textarea")?.value).toBe("测试草稿");
    await dialogClick("取消");
    expect(host.querySelector("textarea")).toBeNull();
    await click("模板中心");
    expect(host.querySelector(".ws-launch, .ws-compose, .ws-recent, .ws-write")).toBeNull();
    expect(host.querySelectorAll(".ws-template-grid button")).toHaveLength(6);
    await click("项目与技术");
    await click("项目验收报告");
    expect(host.querySelector("textarea")?.value).toContain("复验方法");
    const field = host.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(field, "验收草稿");
      field.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await click("经营与人事");
    await click("经营月报");
    expect(host.querySelector("textarea")?.value).toContain("达成率");
    await click("项目与技术");
    await click("项目验收报告");
    expect(host.querySelector("textarea")?.value).toBe("验收草稿");
    await click("常用模板");
    await click("合同");
    expect(host.querySelector("textarea")?.value).toContain("合同");
    await click("返回工作台");
    expect(host.querySelector("textarea")).toBeNull();
    await click("新建文档");
    await dialogClick("创建空白文档");
    expect(host.textContent).toContain("空白文档.docx");
    expect(host.querySelector(".ws-launch, .ws-compose, .ws-recent, .ws-write")).toBeNull();
    await click("Word 专家");
    expect(host.querySelector(".ws-write")).toBeTruthy();
    expect(host.querySelector<HTMLTextAreaElement>(".ws-write textarea")?.value).toBe("");
    await click("返回工作台");
    expect(host.querySelector("textarea")).toBeNull();
    await click("2");
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({offset: 10, limit: 10, docx_only: true}));
    expect(host.textContent).toContain("Last.docx");
    expect(host.textContent).not.toContain("Report.DOCX");
    await click("1");
    await click("模板中心");
    await click("技术方案");
    await click("套用模板");
    expect(host.querySelector("textarea")?.value).toContain("技术方案");
    expect(host.querySelector(".ws-recent")).toBeNull();
    await click("返回工作台");
    await click("打开");
    expect(host.querySelector('[data-testid="preview"]')?.textContent).toBe("Report.DOCX");
    await click("质量检查");
    expect(host.querySelector("textarea")?.value).toContain("只做审阅");
    expect(create).not.toHaveBeenCalled();
    create.mockResolvedValue(conversation);
    await click("发送给 Word 专家");
    expect(create).toHaveBeenCalledWith("writer", "craft");
    expect(send.mock.calls[0][0]?.[0].name).toBe("Report.DOCX");
    expect(useChat.getState().input).toContain("只做审阅");
    expect(host.textContent).toContain("chat");
    if (!success) expect(useUi.getState().error).toBe("Attachment could not be parsed");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    useWorkspace.setState(previous, true);
    useChat.setState(chat, true);
    useUi.setState(ui, true);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
