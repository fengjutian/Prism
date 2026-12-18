import {create} from "zustand";
import {api} from "../api";
import type {Agent} from "../types";
import {useUi} from "./ui";
import {DEFAULT_SYSTEM_PROMPT} from "../shared/defaultPrompt";

interface WorkspaceState {
  /** 真实 Agent（含专家、子代理）。 */
  agents: Agent[];
  /** 评测 runner 自动创建的 Agent（名字以 `eval:` 开头）。 */
  evalAgents: Agent[];
  /** 用户手动固定到顶部 Dock 的 Agent，顺序即 Dock 里的展示顺序。 */
  dockAgentIds: string[];
  activeAgentId: string | null;
  loading: boolean;
  loaded: boolean;
  loadFailed: boolean;
  load: () => Promise<void>;
  setActive: (id: string) => void;
  upsert: (agent: Agent) => void;
  /** 把 Agent 加到 Dock 末尾；重复添加不会产生重复项。 */
  addToDock: (agentId: string) => void;
  /** 把 Agent 从 Dock 移除，不影响 Agent 本身。 */
  removeFromDock: (agentId: string) => void;
  /** 把 Agent 拖到另一个 Agent 的前面或后面；分组顺序和 Dock 顺序都会写到本地偏好里。 */
  moveAgent: (agentId: string, targetId: string, side: "before" | "after") => void;
  create: (name: string) => Promise<Agent | null>;
  reset: () => void;
}

/** Agent 拖拽排序的本地持久化键，按当前浏览器/桌面端保存。 */
export const AGENT_ORDER_STORAGE_KEY = "agent-platform.agent-order";
/** 顶部 Dock 的本地持久化键；只保存用户手动添加过的 Agent。 */
export const AGENT_DOCK_STORAGE_KEY = "agent-platform.agent-dock";

function readIdList(key: string): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(key) ?? "[]") as unknown;
    if (!Array.isArray(parsed)) return [];
    return [...new Set(parsed.filter((id): id is string => typeof id === "string"))];
  } catch {
    return [];
  }
}

function saveIdList(key: string, ids: string[]) {
  try {
    localStorage.setItem(key, JSON.stringify(ids));
  } catch {
    /* 本地存储不可用时，当前会话里的选择仍然生效。 */
  }
}

function readDockIds(): string[] {
  return readIdList(AGENT_DOCK_STORAGE_KEY);
}

function saveDockIds(ids: string[]) {
  saveIdList(AGENT_DOCK_STORAGE_KEY, ids);
}

function saveAgentOrder(agents: Agent[], evalAgents: Agent[]) {
  saveIdList(
    AGENT_ORDER_STORAGE_KEY,
    [...agents, ...evalAgents].map((agent) => agent.id),
  );
}

/** 已保存的顺序优先；没记录过的新 Agent 保持 newest-first，排在已知 Agent 前面。 */
function applyAgentOrder(items: Agent[], order: string[]): Agent[] {
  if (!order.length) return items;
  const rank = new Map(order.map((id, index) => [id, index]));
  const known = items
    .filter((item) => rank.has(item.id))
    .sort((a, b) => (rank.get(a.id) ?? 0) - (rank.get(b.id) ?? 0));
  const fresh = items.filter((item) => !rank.has(item.id));
  return [...fresh, ...known];
}

function moveWithin(items: Agent[], agentId: string, targetId: string, side: "before" | "after"): Agent[] {
  const from = items.findIndex((item) => item.id === agentId);
  if (from < 0 || !items.some((item) => item.id === targetId)) return items;
  const next = [...items];
  const [moved] = next.splice(from, 1);
  const targetAt = next.findIndex((item) => item.id === targetId);
  next.splice(side === "before" ? targetAt : targetAt + 1, 0, moved);
  return next;
}

function moveIdWithin(ids: string[], agentId: string, targetId: string, side: "before" | "after"): string[] {
  const from = ids.indexOf(agentId);
  const targetAtRaw = ids.indexOf(targetId);
  if (from < 0 || targetAtRaw < 0 || agentId === targetId) return ids;
  const next = [...ids];
  const [moved] = next.splice(from, 1);
  const targetAt = next.indexOf(targetId);
  next.splice(side === "before" ? targetAt : targetAt + 1, 0, moved);
  return next;
}

/**
 * 列表一律「新 → 旧」。
 *
 * 服务端按 `created_at desc` 返回，但新建的 Agent 是本地拼进列表的：
 * 追加到末尾会让它沉到轨道最右端（要翻好几屏才看得到），
 * 所以新增一律插到它按时间该在的位置——通常就是最前面。
 */
function newestFirst(items: Agent[]): Agent[] {
  // 同一秒建的几条时间戳相同，sort 是稳定排序，此时保持服务端给的先后。
  return [...items].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
}

/** 新 Agent 插到最前面；时间戳更旧（补录、导入）时插到它该在的位置。 */
function insertNewest(items: Agent[], agent: Agent): Agent[] {
  // 用 `<`（而不是 `<=`）：同一秒批量建出来的几条保持加入顺序，不会整批倒过来。
  const at = items.findIndex((item) => Date.parse(item.created_at) < Date.parse(agent.created_at));
  if (at < 0) return [...items, agent];
  return [...items.slice(0, at), agent, ...items.slice(at)];
}

function upsertInto(items: Agent[], agent: Agent): Agent[] {
  // 已有条目只换内容，不换位置：改个名字不该把它弹到列表最前面。
  return items.some((item) => item.id === agent.id)
    ? items.map((item) => (item.id === agent.id ? agent : item))
    : insertNewest(items, agent);
}

export const useWorkspace = create<WorkspaceState>((set, get) => ({
  agents: [],
  evalAgents: [],
  dockAgentIds: [],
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
      // includeEval：一次把评测 Agent 也拿回来，在本地分成两组，两组都展示。
      const page = await api.agents(0, 200, true, true);
      const order = readIdList(AGENT_ORDER_STORAGE_KEY);
      const agents = applyAgentOrder(newestFirst(page.items.filter((item) => !item.is_eval)), order);
      const evalAgents = applyAgentOrder(newestFirst(page.items.filter((item) => item.is_eval)), order);
      const current = get().activeAgentId;
      // 当前选中的仍可用就保留（评测 Agent 也属于可见列表）。
      const currentUsable =
        agents.some((item) => item.id === current) || evalAgents.some((item) => item.id === current);
      const defaultAgentId = agents[0]?.id ?? evalAgents[0]?.id ?? null;
      // Dock 为空（首次使用、保存过空 Dock 或原 Agent 已不存在）时默认选中第一个 Agent，
      // 避免顶部轨道空着。
      const storedDockIds = readDockIds();
      const hasUsableDock = storedDockIds.some((id) =>
        [...agents, ...evalAgents].some((agent) => agent.id === id),
      );
      let dockAgentIds = storedDockIds;
      if (!hasUsableDock) {
        dockAgentIds = defaultAgentId ? [defaultAgentId] : [];
        saveDockIds(dockAgentIds);
      }
      // 没有明确选中项时跟随 Dock 的第一个 Agent，保证顶部高亮和聊天区标题一致。
      const firstDockedId =
        dockAgentIds.find(
          (id) => agents.some((item) => item.id === id) || evalAgents.some((item) => item.id === id),
        ) ?? null;
      set({
        agents,
        evalAgents,
        dockAgentIds,
        activeAgentId: current && currentUsable ? current : (firstDockedId ?? defaultAgentId),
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
  addToDock: (agentId) =>
    set((state) => {
      const exists =
        state.agents.some((item) => item.id === agentId) ||
        state.evalAgents.some((item) => item.id === agentId);
      if (!exists || state.dockAgentIds.includes(agentId)) return {};
      const dockAgentIds = [...state.dockAgentIds, agentId];
      saveDockIds(dockAgentIds);
      return {dockAgentIds};
    }),
  removeFromDock: (agentId) =>
    set((state) => {
      if (!state.dockAgentIds.includes(agentId)) return {};
      const remaining = state.dockAgentIds.filter((id) => id !== agentId);
      // 移除最后一个时默认选中剩余 Agent 里的第一个，避免顶部 Dock 变空。
      const fallbackId =
        remaining.length > 0
          ? null
          : ([...state.agents, ...state.evalAgents].find((item) => item.id !== agentId)?.id ?? null);
      const dockAgentIds = fallbackId ? [fallbackId] : remaining;
      saveDockIds(dockAgentIds);
      return {dockAgentIds};
    }),
  moveAgent: (agentId, targetId, side) =>
    set((state) => {
      const inAgents = state.agents.some((item) => item.id === agentId);
      const inEvalAgents = state.evalAgents.some((item) => item.id === agentId);
      if (!inAgents && !inEvalAgents) return {};
      // 真实 Agent 和评测 Agent 分属两组，组内顺序仍分别保存；
      // Dock 是一条独立的轨道，两个组的 Agent 都固定在里面时可以跨组排序。
      const agents = inAgents ? moveWithin(state.agents, agentId, targetId, side) : state.agents;
      const evalAgents = inAgents ? state.evalAgents : moveWithin(state.evalAgents, agentId, targetId, side);
      const dockAgentIds =
        state.dockAgentIds.includes(agentId) && state.dockAgentIds.includes(targetId)
          ? moveIdWithin(state.dockAgentIds, agentId, targetId, side)
          : state.dockAgentIds;
      if (agents === state.agents && evalAgents === state.evalAgents && dockAgentIds === state.dockAgentIds) {
        return {};
      }
      if (agents !== state.agents || evalAgents !== state.evalAgents) {
        saveAgentOrder(agents, evalAgents);
      }
      if (dockAgentIds !== state.dockAgentIds) saveDockIds(dockAgentIds);
      return {agents, evalAgents, dockAgentIds};
    }),
  upsert: (agent) =>
    set((state) => {
      if (agent.is_eval) {
        const existed = state.evalAgents.some((item) => item.id === agent.id);
        const evalAgents = upsertInto(state.evalAgents, agent);
        if (!existed) saveAgentOrder(state.agents, evalAgents);
        return {evalAgents};
      }
      const existed = state.agents.some((item) => item.id === agent.id);
      const agents = upsertInto(state.agents, agent);
      if (!existed) saveAgentOrder(agents, state.evalAgents);
      return {agents};
    }),
  create: async (name) => {
    try {
      const created = await api.createAgent({
        name,
        description: "AI assistant",
        system_prompt: DEFAULT_SYSTEM_PROMPT,
      });
      set((state) => {
        const agents = insertNewest(state.agents, created);
        saveAgentOrder(agents, state.evalAgents);
        return {agents, activeAgentId: created.id};
      });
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
      dockAgentIds: [],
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
