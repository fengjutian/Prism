import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {MemoryRouter} from "react-router-dom";
import {PreferencesProvider} from "../../preferences/Preferences";
import {useWorkspace} from "../../stores/workspace";
import {api} from "../../api";
import type {Agent} from "../../types";
import {AgentStudio} from "./AgentStudio";
import {draftDiff, draftFromAgent} from "./studioDraft";
import {DEFAULT_SYSTEM_PROMPT} from "../../shared/defaultPrompt";

const agent: Agent = {
  id: "agent-1",
  name: "写作助手",
  description: "起稿与润色",
  system_prompt: "You are a writer.",
  model: "gpt-4o-mini",
  supports_image_input: false,
  skill_names: ["polite", "outline"],
  secret_names: ["GITHUB_TOKEN"],
  welcome_message: "欢迎来到写作台",
  quick_prompts: [{title: "润色", prompt: "润色这段文字"}],
  avatar_sha256: null,
  avatar_content_type: null,
  avatar_updated_at: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

/**
 * Studio 的分区、未保存提示和预览都依赖 zustand 的**客户端**快照；
 * `renderToStaticMarkup` 读的是 getInitialState（空列表），所以这里用 jsdom + createRoot。
 */
async function renderClient(): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={["/studio"]}>
        <PreferencesProvider>
          <AgentStudio />
        </PreferencesProvider>
      </MemoryRouter>,
    );
  });
  // 挂载后的 catalog / tools / runs 请求都返回 Promise；再冲一轮微任务，
  // 让这些 setState 也落在 act 里，避免测试日志被 act 警告淹没。
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return container;
}

const mounted: {root: Root; container: HTMLElement}[] = [];

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
});

function page<T>(items: T[]): {items: T[]; total: number; limit: number; offset: number} {
  return {items, total: items.length, limit: 50, offset: 0};
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  // jsdom 不实现 matchMedia；主题固定为 light，避免走 prefers-color-scheme 分支。
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.spyOn(api, "skills").mockResolvedValue(page([]));
  vi.spyOn(api, "secrets").mockResolvedValue([]);
  vi.spyOn(api, "enabledModels").mockResolvedValue({models: ["gpt-4o-mini"]});
  vi.spyOn(api, "agentTools").mockResolvedValue(page([]));
  vi.spyOn(api, "runs").mockResolvedValue(page([]));
  vi.spyOn(api, "agentVersions").mockResolvedValue([]);
  vi.spyOn(api, "agentReleases").mockResolvedValue([]);
  vi.spyOn(api, "semanticCacheStats").mockResolvedValue({entries: 0, hits: 0});
  useWorkspace.setState({agents: [], activeAgentId: null, loading: false, loaded: true});
});

describe("Studio 草稿", () => {
  it("空 Agent 给出可编辑的默认值", () => {
    expect(draftFromAgent(null)).toEqual({
      name: "",
      description: "",
      model: "",
      system_prompt: DEFAULT_SYSTEM_PROMPT,
      skill_names: [],
      secret_names: [],
      welcome_message: "",
      quick_prompts: [],
      semantic_cache_enabled: false,
      directory_guard_enabled: false,
      local_directory_access: "deny",
    });
  });

  it("按字段报告未保存改动", () => {
    const draft = {...draftFromAgent(agent), name: "新名字", model: "gpt-4o"};
    expect(draftDiff(draft, agent)).toEqual(["名称", "模型"]);
  });

  it("技能与凭据按集合比较，顺序变化不算改动", () => {
    const draft = {
      ...draftFromAgent(agent),
      skill_names: ["outline", "polite"],
      secret_names: ["GITHUB_TOKEN"],
    };
    expect(draftDiff(draft, agent)).toEqual([]);
  });

  it("新增或删除技能会被发现", () => {
    const draft = {...draftFromAgent(agent), skill_names: ["polite"]};
    expect(draftDiff(draft, agent)).toContain("技能");
  });

  it("欢迎语与快捷提示的变化单独报告", () => {
    const welcome = {...draftFromAgent(agent), welcome_message: "新欢迎语"};
    expect(draftDiff(welcome, agent)).toEqual(["欢迎语"]);
    const prompts = {...draftFromAgent(agent), quick_prompts: [{title: "润色", prompt: "换一种说法"}]};
    expect(draftDiff(prompts, agent)).toEqual(["快捷提示"]);
  });

  it("快捷提示缺省 icon / color 与空串等价", () => {
    const withDefaults = {
      ...draftFromAgent(agent),
      quick_prompts: [{title: "润色", prompt: "润色这段文字", icon: "", color: ""}],
    };
    expect(draftDiff(withDefaults, agent)).toEqual([]);
  });

  it("新建 Agent 没有基线，不报告差异", () => {
    expect(draftDiff(draftFromAgent(null), null)).toEqual([]);
  });

  it("语义缓存开关是草稿差异的一部分", () => {
    const draft = {...draftFromAgent(agent), semantic_cache_enabled: true};
    expect(draftDiff(draft, agent)).toEqual(["语义缓存"]);
  });
});

describe("Studio 页面", () => {
  it("没有 Agent 时给出创建入口，而不是空白三栏", async () => {
    const container = await renderClient();
    expect(container.textContent).toContain("Agent Studio");
    expect(container.textContent).toContain("还没有 Agent");
    expect(container.textContent).toContain("新建 Agent");
  });

  it("有 Agent 时渲染配置、预览与发布分区", async () => {
    useWorkspace.setState({agents: [agent], activeAgentId: agent.id, loading: false, loaded: true});
    const container = await renderClient();
    const text = container.textContent ?? "";
    expect(text).toContain("写作助手");
    expect(text).toContain("已保存");
    for (const label of [
      "身份",
      "模型与提示词",
      "技能与凭据",
      "工具与策略",
      "组成图",
      "编排",
      "版本与发布",
    ]) {
      expect(text).toContain(label);
    }
    expect(text).toContain("预览");
    expect(text).toContain("最近运行");
    expect(text).toContain("用真实运行验证配置");
    expect(text).toContain("欢迎语");
    expect(text).toContain("快捷提示");
    expect(text).toContain("上传头像");
  });
});
