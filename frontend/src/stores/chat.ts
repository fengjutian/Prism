import {create} from "zustand";
import {ApiError, api, resumeRunStream, sendMessageStream} from "../api";
import type {Conversation, Message} from "../types";
import {tr} from "../preferences/Preferences";
import {useUi} from "./ui";
import {useWorkspace} from "./workspace";

/** 只保留最后一次消息加载，避免快速切换会话时旧响应覆盖新状态。 */
let messageLoad = 0;

interface SendOptions {
  onApprovalRequired?: (tool: string) => void;
}

interface ChatState {
  conversations: Conversation[];
  conversation: Conversation | null;
  messages: Message[];
  input: string;
  busy: boolean;
  pendingText: string;
  streamText: string;
  streamTools: string[];
  loadedAgentId: string | null;
  load: (agentId: string, focus?: Conversation | null) => Promise<void>;
  open: (conversation: Conversation) => Promise<void>;
  create: () => Promise<void>;
  send: (files?: readonly File[], options?: SendOptions) => Promise<boolean>;
  fork: () => Promise<void>;
  changeMode: (mode: "ask" | "plan" | "craft") => Promise<void>;
  setInput: (value: string) => void;
  reset: () => void;
}

export const useChat = create<ChatState>((set, get) => ({
  conversations: [],
  conversation: null,
  messages: [],
  input: "",
  busy: false,
  pendingText: "",
  streamText: "",
  streamTools: [],
  loadedAgentId: null,

  load: async (agentId, focus = null) => {
    const token = ++messageLoad;
    set({loadedAgentId: agentId, conversations: focus ? [focus] : [], conversation: null, messages: []});
    if (focus) {
      set({conversation: focus});
    }
    try {
      const page = await api.conversations(agentId);
      if (token !== messageLoad || get().loadedAgentId !== agentId) return;
      const items = focus && !page.items.some((item) => item.id === focus.id)
        ? [focus, ...page.items]
        : page.items;
      set({conversations: items});
      if (focus) {
        set({conversation: focus});
        await get().open(focus);
      }
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  open: async (target) => {
    const token = ++messageLoad;
    set({conversation: target, messages: []});
    try {
      const page = await api.messages(target.id);
      if (token === messageLoad) set({messages: page.items});
    } catch (error) {
      if (token === messageLoad) useUi.getState().handle(error);
    }
  },

  create: async () => {
    const agent = useWorkspace.getState();
    const id = agent.activeAgentId;
    if (!id) return;
    try {
      const created = await api.createConversation(id);
      set((state) => ({conversations: [created, ...state.conversations]}));
      await get().open(created);
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  send: async (files = [], options) => {
    const state = get();
    const text = state.input.trim();
    const conversation = state.conversation;
    if (!conversation || (!text && !files.length) || state.busy) return false;
    const conversationId = conversation.id;
    const ui = useUi.getState();
    set({
      input: "",
      busy: true,
      pendingText: [text, ...files.map((file) => file.name)].filter(Boolean).join("\n"),
      streamText: "",
      streamTools: [],
    });
    ui.clearError();

    let runId = "";
    let settled = false;
    let failed = false;
    const applyCompleted = (payload: {user_message: Message; assistant_message: Message}) => {
      settled = true;
      set((current) => ({messages: [...current.messages, payload.user_message, payload.assistant_message]}));
    };

    try {
      await sendMessageStream(conversationId, text, {
        onStarted: (id) => { runId = id; },
        onDelta: (chunk) => set((current) => ({streamText: current.streamText + chunk})),
        onToolCall: (tool) => set((current) => ({streamTools: [...current.streamTools, tool]})),
        onToolResult: (tool, status) => set((current) => ({streamTools: [...current.streamTools, `${tool}:${status}`]})),
        onCompleted: applyCompleted,
        onApprovalRequired: (_approvalId, tool) => {
          ui.setNotice(tr("工具 {0} 需要人工审批，已转到「审批」视图", tool));
          options?.onApprovalRequired?.(tool);
        },
        onError: (code, message) => {
          settled = true;
          failed = true;
          ui.setError(`${code}: ${message}`);
          set({input: text});
        },
      }, files);
      return !failed;
    } catch (error) {
      // 网络中断：服务端会把这次运行跑完，用回放接口把最终结果取回来。
      if (runId && !settled && !(error instanceof ApiError)) {
        ui.setError(tr("连接中断，正在恢复本次运行的结果…"));
        try {
          await resumeRunStream(runId, {
            onCompleted: applyCompleted,
            onEnd: (status, reason) => {
              if (status === "succeeded") ui.clearError();
              else ui.setError(tr("本次运行未完成：{0}{1}", status, reason ? `（${reason}）` : ""));
            },
          });
          return true;
        } catch (resumeError) {
          ui.handle(resumeError);
        }
      }
      ui.handle(error);
      set({input: text});
      return false;
    } finally {
      set({busy: false, pendingText: "", streamText: "", streamTools: []});
    }
  },

  fork: async () => {
    const conversation = get().conversation;
    if (!conversation) return;
    try {
      const result = await api.forkConversation(conversation.id);
      const page = await api.conversations(conversation.agent_id);
      set({conversations: page.items});
      await get().open(result.conversation);
      useUi.getState().setNotice(
        tr("已分叉出「{0}」，复制了 {1} 条消息", result.conversation.title, result.messages));
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  changeMode: async (mode) => {
    const conversation = get().conversation;
    if (!conversation || conversation.mode === mode) return;
    try {
      const updated = await api.updateConversation(conversation.id, {mode});
      set((state) => ({
        conversation: updated,
        conversations: state.conversations.map((item) => (item.id === updated.id ? updated : item)),
      }));
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  setInput: (value) => set({input: value}),

  reset: () => set({
    conversations: [],
    conversation: null,
    messages: [],
    input: "",
    busy: false,
    pendingText: "",
    streamText: "",
    streamTools: [],
    loadedAgentId: null,
  }),
}));
