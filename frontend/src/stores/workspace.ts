import {create} from "zustand";
import {api} from "../api";
import type {Agent} from "../types";
import {useUi} from "./ui";
import {DEFAULT_SYSTEM_PROMPT} from "../shared/defaultPrompt";

interface WorkspaceState {
  /** 真实 Agent（含专家、子代理）。工作区默认只展示这一批。 */
  agents: Agent[];
  /** 评测 runner 自动创建的 Agent（名字以 `eval:` 开头）。默认收起。 */
  evalAgents: Agent[];
  /** 是否展开评测 Agent。 */
  showEvalAgents: boolean;
  activeAgentId: string | null;
  loading: boolean;
  loaded: boolean;
  loadFailed: boolean;
  load: () => Promise<void>;
  setActive: (id: string) => void;
  toggleEvalAgents: () => void;
  upsert: (agent: Agent) => void;
  create: (name: string) => Promise<Agent | null>;
  reset: () => void;
}

function upsertInto(items: Agent[], agent: Agent): Agent[] {
  return items.some((item) => item.id === agent.id)
    ? items.map((item) => (item.id === agent.id ? agent : item))
    : [...items, agent];
}

export const useWorkspace = create<WorkspaceState>((set, get) => ({
  agents: [],
  evalAgents: [],
  showEvalAgents: false,
  activeAgentId: null,
  loading: false,
  loaded: false,
  loadFailed: false,
  load: async () => {
    if (get().loading) return;
    set({loading: true, loadFailed: false});
    try {
      // ensureDefault：一个 Agent 都没有的租户按需建一个默认的。
      // 空列表对新用户是死路——聊天页没有可选对象，工作区看着像坏了。
      //
      // includeEval：一次把评测 Agent 也拿回来，在本地分成两组。
      // 它们默认收起（跑一次评测就会多出好几条），但「显示评测」是个开关，
      // 不该为了它再打一次列表接口。
      const page = await api.agents(0, 200, true, true);
      const agents = page.items.filter((item) => !item.is_eval);
      const evalAgents = page.items.filter((item) => item.is_eval);
      const current = get().activeAgentId;
      // 当前选中的仍可用就保留；评测 Agent 在收起状态下不算「可用」，
      // 否则会留下一个列表里看不见、却在聊天页生效的选中项。
      const currentUsable =
        agents.some((item) => item.id === current) ||
        (get().showEvalAgents && evalAgents.some((item) => item.id === current));
      set({
        agents,
        evalAgents,
        activeAgentId: current && currentUsable ? current : (agents[0]?.id ?? evalAgents[0]?.id ?? null),
        loaded: true,
      });
    } catch (error) {
      set({loadFailed: true});
      useUi.getState().handle(error);
    } finally {
      set({loading: false});
    }
  },
  setActive: (id) => set({activeAgentId: id}),
  toggleEvalAgents: () =>
    set((state) => {
      const showEvalAgents = !state.showEvalAgents;
      const hiddenCurrent =
        !showEvalAgents && state.evalAgents.some((item) => item.id === state.activeAgentId);
      return {
        showEvalAgents,
        // 收起时如果正停在某个评测 Agent 上，回落到第一个真实 Agent。
        activeAgentId: hiddenCurrent ? (state.agents[0]?.id ?? null) : state.activeAgentId,
      };
    }),
  upsert: (agent) =>
    set((state) =>
      agent.is_eval
        ? {evalAgents: upsertInto(state.evalAgents, agent)}
        : {agents: upsertInto(state.agents, agent)},
    ),
  create: async (name) => {
    try {
      const created = await api.createAgent({
        name,
        description: "AI assistant",
        system_prompt: DEFAULT_SYSTEM_PROMPT,
      });
      set((state) => ({agents: [...state.agents, created], activeAgentId: created.id}));
      return created;
    } catch (error) {
      useUi.getState().handle(error);
      return null;
    }
  },
  reset: () =>
    set({
      agents: [],
      evalAgents: [],
      showEvalAgents: false,
      activeAgentId: null,
      loaded: false,
      loadFailed: false,
    }),
}));

export function useAgentsLoading() {
  return useWorkspace((state) => state.loading || (!state.loaded && !state.loadFailed));
}

/** 当前选中的 Agent；agentId 变化时返回新对象，便于 hooks 依赖。 */
export function useActiveAgent(): Agent | null {
  return useWorkspace(
    (state) =>
      state.agents.find((agent) => agent.id === state.activeAgentId) ??
      state.evalAgents.find((agent) => agent.id === state.activeAgentId) ??
      null,
  );
}
