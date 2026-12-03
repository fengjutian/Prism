import {create} from "zustand";
import {api} from "../api";
import type {Agent} from "../types";
import {useUi} from "./ui";

interface WorkspaceState {
  agents: Agent[];
  activeAgentId: string | null;
  loading: boolean;
  loaded: boolean;
  loadFailed: boolean;
  load: () => Promise<void>;
  setActive: (id: string) => void;
  upsert: (agent: Agent) => void;
  create: (name: string) => Promise<Agent | null>;
  reset: () => void;
}

export const useWorkspace = create<WorkspaceState>((set, get) => ({
  agents: [],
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
      const page = await api.agents(0, 200, true);
      const agents = page.items;
      const current = get().activeAgentId;
      set({
        agents,
        activeAgentId: current && agents.some((item) => item.id === current)
          ? current
          : agents[0]?.id ?? null,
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
  upsert: (agent) => set((state) => ({
    agents: state.agents.some((item) => item.id === agent.id)
      ? state.agents.map((item) => (item.id === agent.id ? agent : item))
      : [...state.agents, agent],
  })),
  create: async (name) => {
    try {
      const created = await api.createAgent({
        name,
        description: "AI assistant",
        system_prompt: "You are a helpful assistant. Answer in Chinese unless asked otherwise.",
        model: "gpt-4o-mini",
      });
      set((state) => ({agents: [...state.agents, created], activeAgentId: created.id}));
      return created;
    } catch (error) {
      useUi.getState().handle(error);
      return null;
    }
  },
  reset: () => set({agents: [], activeAgentId: null, loaded: false, loadFailed: false}),
}));

export function useAgentsLoading() {
  return useWorkspace((state) => state.loading || (!state.loaded && !state.loadFailed));
}

/** 当前选中的 Agent；agentId 变化时返回新对象，便于 hooks 依赖。 */
export function useActiveAgent(): Agent | null {
  return useWorkspace((state) =>
    state.agents.find((agent) => agent.id === state.activeAgentId) ?? null);
}
