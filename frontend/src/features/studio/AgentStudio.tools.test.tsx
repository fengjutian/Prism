import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {MemoryRouter} from "react-router-dom";
import {PreferencesProvider} from "../../preferences/Preferences";
import {useWorkspace} from "../../stores/workspace";
import {api} from "../../api";
import type {Agent, AgentTool} from "../../types";
import {AgentStudio} from "./AgentStudio";

/**
 * 工具清单是异步拿到的，而 Agent 可以随时切换。
 *
 * 这组用例盯住一件事：**组成图里画的工具必须属于当前选中的 Agent**。
 * 切换 Agent 后到新数据回来之前（或者干脆查失败了），图上不能还留着
 * 上一个 Agent 的工具名——那会被读成当前 Agent 的授权。
 *
 * 组成图本体是懒加载的 React Flow，在 jsdom 里量不到尺寸、不会渲染节点；
 * 所以这里直接把它的入参截下来断言，盯的是「Studio 递给图的那份数据」。
 */

interface GraphProps {
  agent: Agent;
  tools: AgentTool[];
  toolsState: "ready" | "loading" | "error";
}

const {graphSpy} = vi.hoisted(() => ({graphSpy: vi.fn()}));
vi.mock("./AgentCompositionGraph", () => ({
  AgentCompositionGraph: (props: GraphProps) => {
    graphSpy(props);
    return (
      <div
        data-testid="composition-graph"
        data-tools-state={props.toolsState}
        data-tools={props.tools.map((tool) => tool.name).join(",")}
      />
    );
  },
}));

const agentA: Agent = {
  id: "agent-a",
  name: "甲助手",
  description: "",
  system_prompt: "p",
  model: "gpt-4o-mini",
  supports_image_input: false,
  skill_names: [],
  secret_names: [],
  welcome_message: "",
  quick_prompts: [],
  avatar_sha256: null,
  avatar_content_type: null,
  avatar_updated_at: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};
const agentB: Agent = {...agentA, id: "agent-b", name: "乙助手"};

const mounted: {root: Root; container: HTMLElement}[] = [];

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
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return container;
}

function page<T>(items: T[]): {items: T[]; total: number; limit: number; offset: number} {
  return {items, total: items.length, limit: 50, offset: 0};
}

/** 按钮里除了标题还带模型名，所以按「包含」匹配。 */
function clickText(container: HTMLElement, text: string): boolean {
  const hit = Array.from(container.querySelectorAll("button")).find((node) =>
    (node.textContent ?? "").includes(text),
  );
  if (!hit) return false;
  act(() => {
    hit.dispatchEvent(new MouseEvent("click", {bubbles: true}));
  });
  return true;
}

function toolPage(name: string) {
  return page([
    {
      name,
      description: "",
      execution_type: "builtin",
      enabled: true,
      allowed: true,
      reason: "",
    },
  ]);
}

/** 图最后一次拿到的入参。 */
function lastGraphProps(): GraphProps {
  const call = graphSpy.mock.calls.at(-1);
  if (!call) throw new Error("组成图还没渲染过");
  return call[0] as GraphProps;
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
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
  vi.spyOn(api, "runs").mockResolvedValue(page([]));
  vi.spyOn(api, "agentVersions").mockResolvedValue([]);
  vi.spyOn(api, "agentReleases").mockResolvedValue([]);
  useWorkspace.setState({agents: [], activeAgentId: null, loading: false, loaded: true});
  graphSpy.mockClear();
});

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
});

describe("组成图的工具清单", () => {
  it("自己的清单到位时，图上画的是这份清单", async () => {
    vi.spyOn(api, "agentTools").mockResolvedValue(toolPage("tool_of_agent_a"));
    useWorkspace.setState({
      agents: [agentA, agentB],
      activeAgentId: agentA.id,
      loading: false,
      loaded: true,
    });
    const container = await renderClient();

    expect(clickText(container, "组成图")).toBe(true);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    const props = lastGraphProps();
    expect(props.toolsState).toBe("ready");
    expect(props.tools.map((tool) => tool.name)).toEqual(["tool_of_agent_a"]);
  });

  it("切换 Agent 且新清单未返回时，图上不留上一个 Agent 的工具名", async () => {
    vi.spyOn(api, "agentTools").mockImplementation((id: string) => {
      if (id === "agent-a") return Promise.resolve(toolPage("tool_of_agent_a"));
      return new Promise(() => {});
    });
    useWorkspace.setState({
      agents: [agentA, agentB],
      activeAgentId: agentA.id,
      loading: false,
      loaded: true,
    });
    const container = await renderClient();

    expect(clickText(container, "组成图")).toBe(true);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(lastGraphProps().tools.map((tool) => tool.name)).toEqual(["tool_of_agent_a"]);

    expect(clickText(container, "乙助手")).toBe(true);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    const props = lastGraphProps();
    expect(props.tools).toEqual([]);
    expect(props.toolsState).toBe("loading");
  });

  it("切换 Agent 且新清单加载失败时，图上不留上一个 Agent 的工具名", async () => {
    vi.spyOn(api, "agentTools").mockImplementation((id: string) => {
      if (id === "agent-a") return Promise.resolve(toolPage("tool_of_agent_a"));
      return Promise.reject(new Error("boom"));
    });
    useWorkspace.setState({
      agents: [agentA, agentB],
      activeAgentId: agentA.id,
      loading: false,
      loaded: true,
    });
    const container = await renderClient();

    expect(clickText(container, "组成图")).toBe(true);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(lastGraphProps().tools.map((tool) => tool.name)).toEqual(["tool_of_agent_a"]);

    expect(clickText(container, "乙助手")).toBe(true);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    const props = lastGraphProps();
    expect(props.tools).toEqual([]);
    expect(props.toolsState).toBe("error");
  });
});
