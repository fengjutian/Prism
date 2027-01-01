import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Route, Routes} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent} from "../../../types";
import {taskForAgent} from "./agentTasks";
import {TasksPage} from "./TasksPage";

function stubBrowserApis() {
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
}

it("生成 PPT 独立于季度汇报，开始后进入 PPT 专家的对话草稿", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  stubBrowserApis();
  const container = document.createElement("div");
  const root = createRoot(container);
  const previous = useChat.getState();
  const workspace = useWorkspace.getState();
  const agent: Agent = {
    id: "ppt",
    name: "PPT 专家",
    description: null,
    model: "test",
    system_prompt: "",
    supports_image_input: false,
    created_at: "",
    updated_at: "",
    skill_names: ["deck-authoring"],
    quick_prompts: [{title: "做季度汇报", prompt: "请制作季度经营汇报。"}],
  };
  const visio = {
    ...agent,
    id: "visio",
    name: "Visio 制图专家",
    skill_names: [],
    quick_prompts: [{title: "绘制流程图", prompt: "请绘制流程图："}],
  };
  const word = {
    ...agent,
    id: "word",
    name: "Word 专家",
    skill_names: ["document-authoring"],
    quick_prompts: [{title: "写本周周报", prompt: "请写周报："}],
  };
  useWorkspace.setState({agents: [word, agent, visio], activeAgentId: null, dockAgentIds: []});
  vi.spyOn(api, "taskTemplates").mockResolvedValue({items: []});
  try {
    await act(async () => {
      root.render(
        <PreferencesProvider>
          <MemoryRouter initialEntries={["/tasks"]}>
            <Routes>
              <Route path="/tasks" element={<TasksPage />} />
              <Route path="/chat" element={<div>对话页</div>} />
            </Routes>
          </MemoryRouter>
        </PreferencesProvider>,
      );
    });
    const groups = Array.from(container.querySelectorAll(".task-section")).slice(0, 2);
    expect(groups.map((group) => group.querySelector("h2")?.textContent)).toEqual(["办公", "推荐任务"]);
    expect(
      groups.map((group) => Array.from(group.querySelectorAll(".task-agent h3"), (h) => h.textContent)),
    ).toEqual([
      ["生成一份 PPT", "绘制流程图", "生成一份 Word 文档", "生成一份 Excel 表格", "生成思维导图"],
      ["写本周周报", "做季度汇报"],
    ]);
    expect(groups[0].textContent).toContain(".docx");
    expect(groups[0].textContent).toContain("客服试点周五能上线吗");
    await act(async () =>
      container.querySelector<HTMLElement>('[aria-label="打开任务：生成一份 PPT（PPT 专家）"]')?.click(),
    );
    const slides = Array.from(document.querySelectorAll(".task-prompt ol li"), (li) => li.textContent);
    expect(slides).toHaveLength(20);
    expect(slides[0]).toContain("20 页、30 分钟的企业内部培训");
    expect(slides[8]).toContain("练习一");
    expect(slides[14]).toContain("练习二");
    const durations = slides.map((line) => Number(line?.match(/（(\d+) 秒）$/)?.[1]));
    expect(durations.reduce((sum, seconds) => sum + seconds, 0)).toBe(1800);
    expect(slides[10]).toContain("周三抽检 120 条回复");
    await act(async () => document.querySelector<HTMLElement>('[aria-label="开始：生成一份 PPT"]')?.click());
    expect(useChat.getState().pendingPrompt).toBe(slides.map((line, i) => `${i + 1}. ${line}`).join("\n"));
    expect(container.textContent).toBe("对话页");
    expect(useWorkspace.getState().activeAgentId).toBe("ppt");
    expect(useChat.getState()).toMatchObject({
      pendingTaskId: "make-deck",
      pendingPrompt: expect.stringContaining(".pptx"),
    });
  } finally {
    act(() => root.unmount());
    useChat.setState(previous);
    useWorkspace.setState(workspace);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it.each(["首次添加", "企业文档专家", "Word 专家"])(
  "从 Word 模板中心选择研究报告并联合专家（%s）",
  async (source) => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    stubBrowserApis();
    const container = document.createElement("div");
    const root = createRoot(container);
    const previous = useChat.getState();
    const workspace = useWorkspace.getState();
    const word: Agent = {
      id: "word",
      name: source === "首次添加" ? "Word 专家" : source,
      description: null,
      model: "test",
      system_prompt: "",
      supports_image_input: false,
      created_at: "",
      updated_at: "",
      skill_names: ["document-authoring"],
    };
    useWorkspace.setState({
      agents: source === "首次添加" ? [] : [word],
      activeAgentId: null,
      dockAgentIds: [],
      loading: false,
    });
    const createWord = vi
      .spyOn(api, "instantiateAgentTemplate")
      .mockResolvedValue({agent: word, truncated: false});
    vi.spyOn(api, "taskTemplates").mockResolvedValue({items: []});
    try {
      await act(async () =>
        root.render(
          <PreferencesProvider>
            <MemoryRouter initialEntries={["/tasks"]}>
              <Routes>
                <Route path="/tasks" element={<TasksPage />} />
                <Route path="/chat" element={<div>对话页</div>} />
              </Routes>
            </MemoryRouter>
          </PreferencesProvider>,
        ),
      );
      await act(async () => container.querySelector<HTMLElement>(".task-agent .task-compact-hit")?.click());
      if (source === "首次添加") {
        expect(createWord).toHaveBeenCalledWith("document-writer", {locale: "zh", name: "Word 专家"});
        expect(useWorkspace.getState().agents.map((item) => item.name)).toEqual(["Word 专家"]);
      } else {
        expect(createWord).not.toHaveBeenCalled();
      }
      expect(container.querySelectorAll(".task-word-install")).toHaveLength(0);
      for (const label of ["投标书", "研究报告", "联合数据分析、Visio 和 PPT 专家", "开始任务"]) {
        const button = Array.from(document.querySelectorAll("button")).find(
          (el) => el.textContent?.trim() === label,
        );
        expect(button).toBeTruthy();
        await act(async () => button?.click());
        if (label === "投标书") {
          const content = document.querySelector(".task-prompt");
          expect(content?.querySelectorAll("li")).toHaveLength(12);
          expect(content?.textContent).toContain("逐条响应矩阵");
          expect(content?.textContent).toContain("80 万元");
          expect(content?.textContent).toContain("待举证");
        }
      }
      expect(useChat.getState().pendingPrompt).toContain("按工单量加权");
      expect(useChat.getState().pendingPrompt).not.toContain("逐条响应矩阵");
      expect(useChat.getState().pendingPrompt).toContain("Visio 制图专家");
      expect(useWorkspace.getState().activeAgentId).toBe("word");
    } finally {
      act(() => root.unmount());
      useChat.setState(previous);
      useWorkspace.setState(workspace);
      vi.restoreAllMocks();
      vi.unstubAllGlobals();
    }
  },
);
it.each(["首次添加", "Excel 专家", "Excel Expert"])(
  "打开 Excel 模板并将预算任务带到对话（%s）",
  async (source) => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    stubBrowserApis();
    const container = document.createElement("div");
    const root = createRoot(container);
    const previous = useChat.getState();
    const workspace = useWorkspace.getState();
    const excel: Agent = {
      id: "excel",
      name: source === "首次添加" ? "Excel 专家" : source,
      description: null,
      model: "test",
      system_prompt: "",
      supports_image_input: false,
      created_at: "",
      updated_at: "",
      skill_names: ["office-documents"],
    };
    useWorkspace.setState({
      agents: source === "首次添加" ? [] : [excel],
      activeAgentId: null,
      dockAgentIds: [],
      loading: false,
    });
    const createExcel = vi
      .spyOn(api, "instantiateAgentTemplate")
      .mockResolvedValue({agent: excel, truncated: false});
    vi.spyOn(api, "taskTemplates").mockResolvedValue({items: []});
    try {
      await act(async () =>
        root.render(
          <PreferencesProvider>
            <MemoryRouter initialEntries={["/tasks"]}>
              <Routes>
                <Route path="/tasks" element={<TasksPage />} />
                <Route path="/chat" element={<div>对话页</div>} />
              </Routes>
            </MemoryRouter>
          </PreferencesProvider>,
        ),
      );
      await act(async () =>
        container
          .querySelector<HTMLElement>(
            '.task-excel-install .task-compact-hit, [aria-label^="打开任务：生成一份 Excel 表格"]',
          )
          ?.click(),
      );
      if (source === "首次添加") {
        expect(createExcel).toHaveBeenCalledWith("excel-expert", {locale: "zh", name: "Excel 专家"});
      } else {
        expect(createExcel).not.toHaveBeenCalled();
      }
      expect(container.querySelectorAll(".task-excel-install")).toHaveLength(0);
      for (const label of ["库存台账", "预算跟踪", "开始任务"]) {
        const button = Array.from(document.querySelectorAll("button")).find(
          (el) => el.textContent?.trim() === label,
        );
        expect(button).toBeTruthy();
        await act(async () => button?.click());
      }
      expect(useChat.getState().pendingPrompt).toContain("余额和执行率");
      expect(useChat.getState().pendingPrompt).not.toContain("安全库存");
      expect(useWorkspace.getState().activeAgentId).toBe("excel");
    } finally {
      act(() => root.unmount());
      useChat.setState(previous);
      useWorkspace.setState(workspace);
      vi.restoreAllMocks();
      vi.unstubAllGlobals();
    }
  },
);

it("卡片收起详情，抽屉里编辑并开始通用任务", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  stubBrowserApis();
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
  useWorkspace.setState({
    agents: [psychologist, writer, researcher],
    activeAgentId: psychologist.id,
    dockAgentIds: [writer.id],
  });
  vi.spyOn(api, "taskTemplates").mockResolvedValue({
    items: [
      template,
      {
        ...template,
        id: "write-document",
        title: "写文档",
        skills: ["document-authoring"],
        budget: {searches: 0, images: 0, video_seconds: 0},
      },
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
        <PreferencesProvider>
          <MemoryRouter initialEntries={["/tasks"]}>
            <Routes>
              <Route path="/tasks" element={<TasksPage />} />
              <Route path="/chat" element={<div>对话页</div>} />
            </Routes>
          </MemoryRouter>
        </PreferencesProvider>,
      );
    });
    const templateCards = ".task-template:not(.task-agent)";
    expect(container.querySelectorAll(templateCards)).toHaveLength(3);
    expect(
      container.querySelectorAll(
        ".task-agent:not(.task-word-install):not(.task-excel-install):not(.task-mindmap-install)",
      ),
    ).toHaveLength(3);
    expect(container.textContent).toContain("搜索 12 次");
    expect(container.textContent).toContain("图片 2 张");
    expect(container.textContent).not.toContain("视频 0 秒");
    expect(container.querySelector(".task-prompt")).toBeNull();
    expect(container.querySelector('[aria-label="开始：做 PPT"]')).toBeNull();

    await act(async () => container.querySelector<HTMLElement>('[aria-label="打开任务：市场调研"]')?.click());
    const drawer = document.querySelector<HTMLElement>(".ui-drawer");
    expect(drawer).not.toBeNull();
    expect(drawer?.textContent).toContain("请调研市场");
    expect(drawer?.textContent).toContain("搜索 12 次");
    expect(drawer?.textContent).toContain("图片 2 张");
    expect(drawer?.textContent).not.toContain("视频 0 秒");
    expect(drawer?.querySelector('[aria-label="市场调研的执行智能体"]')?.textContent).toContain("分析师");
    expect(drawer?.querySelector<HTMLButtonElement>('[aria-label="开始：市场调研"]')?.disabled).toBe(false);

    await act(async () =>
      drawer?.querySelector<HTMLElement>('[aria-label="编辑任务内容：市场调研"]')?.click(),
    );
    const editor = drawer?.querySelector<HTMLTextAreaElement>("textarea");
    if (!editor) throw new Error("任务编辑器未打开");
    const edit = (value: string) =>
      act(() => {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(editor, value);
        editor.dispatchEvent(new Event("input", {bubbles: true}));
      });
    await edit(" ");
    expect(drawer?.querySelector<HTMLButtonElement>('[aria-label="开始：市场调研"]')?.disabled).toBe(true);
    await act(async () => drawer?.querySelector<HTMLElement>('[aria-label="恢复模板：市场调研"]')?.click());
    expect(editor.value).toBe(template.prompt);
    await edit("比较三家竞品");
    await act(async () => drawer?.querySelector<HTMLElement>('[aria-label="完成编辑：市场调研"]')?.click());
    expect(drawer?.querySelector(".task-prompt p")?.textContent).toBe("比较三家竞品");
    await act(async () => drawer?.querySelector<HTMLElement>('[aria-label="开始：市场调研"]')?.click());
    expect(container.textContent).toBe("对话页");
    expect(useWorkspace.getState().activeAgentId).toBe("research");
    expect(useWorkspace.getState().dockAgentIds).toEqual([writer.id, researcher.id]);
    expect(useChat.getState()).toMatchObject({pendingTaskId: template.id, pendingPrompt: "比较三家竞品"});
  } finally {
    act(() => root.unmount());
    useChat.setState(previous);
    useWorkspace.setState(workspace);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("为每个智能体生成任务卡片，在抽屉里查看并开始", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  stubBrowserApis();
  const container = document.createElement("div");
  const root = createRoot(container);
  const previous = useChat.getState();
  const workspace = useWorkspace.getState();
  const base: Agent = {
    id: "base",
    name: "基础",
    description: null,
    system_prompt: "",
    model: "test",
    supports_image_input: false,
    skill_names: [],
    created_at: "",
    updated_at: "",
  };
  const writer: Agent = {
    ...base,
    id: "writer",
    name: "写作助手",
    description: "写周报和方案",
    skill_names: ["document-authoring"],
    quick_prompts: [{title: "写周报", prompt: "请写一份本周周报"}],
  };
  const analyst: Agent = {
    ...base,
    id: "analyst",
    name: "分析师",
    description: "做市场调研",
    skill_names: ["market-research"],
    tool_names: ["web_search"],
  };
  useWorkspace.setState({
    agents: [writer, analyst],
    activeAgentId: null,
    dockAgentIds: [writer.id, analyst.id],
  });
  vi.spyOn(api, "taskTemplates").mockResolvedValue({items: []});
  try {
    await act(async () => {
      root.render(
        <PreferencesProvider>
          <MemoryRouter initialEntries={["/tasks"]}>
            <Routes>
              <Route path="/tasks" element={<TasksPage />} />
              <Route path="/chat" element={<div>对话页</div>} />
            </Routes>
          </MemoryRouter>
        </PreferencesProvider>,
      );
    });
    const cards = container.querySelectorAll(
      ".task-agent:not(.task-word-install):not(.task-excel-install):not(.task-mindmap-install)",
    );
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent).toContain("写作助手");
    expect(cards[0].querySelector("h3")?.textContent).toContain("写周报");
    expect(cards[1].textContent).toContain("策划早餐套餐试卖");
    expect(cards[1].textContent).toContain("社区咖啡店");
    expect(container.textContent).not.toContain("自检");
    expect(container.textContent).toContain("暂无可用的任务模板。");
    expect(container.querySelector(".task-prompt")).toBeNull();

    await act(async () =>
      container.querySelector<HTMLElement>('[aria-label="打开任务：写周报（写作助手）"]')?.click(),
    );
    const drawer = document.querySelector<HTMLElement>(".ui-drawer");
    expect(drawer?.textContent).toContain("请写一份本周周报");
    expect(drawer?.textContent).toContain("写作助手");
    const preview = drawer?.querySelector(".task-prompt p")?.textContent;
    expect(preview).toContain("下周计划");
    expect(preview).not.toContain("人物");
    expect(taskForAgent({...base, name: "心理学家"}).prompt).toContain("散会后");
    expect(taskForAgent({...base, name: "Visio 制图专家"}).prompt).toContain(".vsdx");
    expect(taskForAgent(base).title).toContain("试点方案");
    const tester = {...base, name: "软件测试工程师"};
    const prompt = "请为以下功能设计分层测试方案，列出风险、测试用例、数据准备和验收标准：";
    const task = taskForAgent({...tester, quick_prompts: [{title: "设计测试方案", prompt}]});
    expect(task.prompt).toContain("14 分 59 秒");
    expect(task.prompt).toContain("至少 8 条用例");
    expect(task.prompt).toBe(taskForAgent(tester).prompt);
    const custom = "请为支付退款流程设计并发测试。";
    expect(taskForAgent({...tester, quick_prompts: [{title: task.title, prompt: custom}]}).prompt).toContain(
      custom,
    );
    expect(drawer?.querySelector<HTMLButtonElement>('[aria-label="开始：写周报"]')?.disabled).toBe(false);
    await act(async () => drawer?.querySelector<HTMLElement>('[aria-label="开始：写周报"]')?.click());
    expect(container.textContent).toBe("对话页");
    expect(useWorkspace.getState().activeAgentId).toBe("writer");
    expect(useWorkspace.getState().dockAgentIds).toEqual([writer.id, analyst.id]);
    expect(useChat.getState().pendingPrompt).toBe(preview);
    expect(useChat.getState().pendingTaskId).toBe("agent-task:writer");
  } finally {
    act(() => root.unmount());
    useChat.setState(previous);
    useWorkspace.setState(workspace);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("折叠配置相同的重复 Agent，并用短 ID 区分同名 Agent", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  stubBrowserApis();
  const container = document.createElement("div");
  const root = createRoot(container);
  const previous = useChat.getState();
  const workspace = useWorkspace.getState();
  const base: Agent = {
    id: "aaaaaa-1111",
    name: "建筑师",
    description: "富有想象力的战略家，对一切都有计划",
    system_prompt: "相同的配置",
    model: "test",
    supports_image_input: false,
    skill_names: [],
    created_at: "",
    updated_at: "",
  };
  const duplicate = {...base, id: "bbbbbb-2222"};
  const older = {...base, id: "cccccc-3333", system_prompt: "较早的不同配置"};
  useWorkspace.setState({agents: [base, duplicate, older], activeAgentId: null});
  vi.spyOn(api, "taskTemplates").mockResolvedValue({items: []});
  try {
    await act(async () => {
      root.render(
        <PreferencesProvider>
          <MemoryRouter initialEntries={["/tasks"]}>
            <Routes>
              <Route path="/tasks" element={<TasksPage />} />
              <Route path="/chat" element={<div>对话页</div>} />
            </Routes>
          </MemoryRouter>
        </PreferencesProvider>,
      );
    });
    const cards = container.querySelectorAll(
      ".task-agent:not(.task-word-install):not(.task-excel-install):not(.task-mindmap-install)",
    );
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent).toContain("建筑师 · aaaaaa");
    expect(cards[1].textContent).toContain("建筑师 · cccccc");
    expect(container.textContent).not.toContain("bbbbbb");
  } finally {
    act(() => root.unmount());
    useChat.setState(previous);
    useWorkspace.setState(workspace);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
