import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Route, Routes} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {useChat} from "../../stores/chat";
import {useWorkspace} from "../../stores/workspace";
import type {Agent} from "../../types";
import {TasksPage} from "./TasksPage";

it("仅显示非零预算并将所选任务带入对话", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  const root = createRoot(container);
  const template = {
    id: "market-research",
    title: "市场调研",
    description: "调研报告",
    prompt: "请调研市场",
    skills: ["market-research"],
    budget: {searches: 12, images: 2, video_seconds: 0},
  };
  const previous = useChat.getState();
  const workspace = useWorkspace.getState();
  const psychologist: Agent = {
    id: "psych",
    name: "心理学家",
    skill_names: [],
    description: null,
    system_prompt: "",
    model: "test",
    supports_image_input: false,
    created_at: "",
    updated_at: "",
  };
  const writer = {...psychologist, id: "writer", name: "写作助手"};
  const researcher = {...psychologist, id: "research", name: "分析师", skill_names: ["market-research"]};
  useWorkspace.setState({agents: [psychologist, writer, researcher], activeAgentId: psychologist.id});
  vi.spyOn(api, "taskTemplates").mockResolvedValue({
    items: [
      template,
      {...template, id: "write-document", title: "写文档", skills: ["document-authoring"]},
      {
        ...template,
        id: "make-deck",
        title: "做 PPT",
        skills: ["deck-authoring"],
        prompt: "1. 确认主题\n2. 制作大纲\n3. 交付",
      },
    ],
  });
  try {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/tasks"]}>
          <Routes>
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/chat" element={<div>对话页</div>} />
          </Routes>
        </MemoryRouter>,
      );
    });
    expect(container.querySelector(".task-prompt p")?.textContent).toBe(template.prompt);
    expect(container.querySelectorAll(".task-prompt")).toHaveLength(3);
    expect(container.textContent).toContain("搜索 12 次");
    expect(container.textContent).toContain("图片 2 张");
    expect(container.textContent).not.toContain("视频 0 秒");
    expect(container.querySelector('[aria-label="写文档的执行智能体"]')?.textContent).toContain("写作助手");
    expect(container.querySelector<HTMLButtonElement>('[aria-label="开始：做 PPT"]')?.disabled).toBe(true);
    expect(useWorkspace.getState().activeAgentId).toBe("psych");
    expect(container.querySelectorAll(".task-prompt li")).toHaveLength(3);
    await act(async () =>
      container.querySelector<HTMLElement>('[aria-label="编辑任务内容：市场调研"]')?.click(),
    );
    const editor = container.querySelector<HTMLTextAreaElement>("textarea")!;
    const edit = (value: string) =>
      act(() => {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(editor, value);
        editor.dispatchEvent(new Event("input", {bubbles: true}));
      });
    await edit(" ");
    expect(container.querySelector<HTMLButtonElement>('[aria-label="开始：市场调研"]')?.disabled).toBe(true);
    await act(async () => container.querySelector<HTMLElement>(".task-prompt-header button")?.click());
    expect(editor.value).toBe(template.prompt);
    await edit("比较三家竞品");
    await act(async () => container.querySelector<HTMLElement>('[aria-label="完成编辑：市场调研"]')?.click());
    expect(container.querySelector(".task-prompt p")?.textContent).toBe("比较三家竞品");
    await act(async () => container.querySelector<HTMLElement>('[aria-label="开始：市场调研"]')?.click());
    expect(container.textContent).toBe("对话页");
    expect(useWorkspace.getState().activeAgentId).toBe("research");
    expect(useChat.getState()).toMatchObject({pendingTaskId: template.id, pendingPrompt: "比较三家竞品"});
  } finally {
    act(() => root.unmount());
    useChat.setState(previous);
    useWorkspace.setState(workspace);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
