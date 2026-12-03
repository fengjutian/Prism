import {create} from "zustand";
import {ApiError, api, resumeRunStream, sendMessageStream} from "../api";
import type {Conversation, Message, ToolResultEntry} from "../types";
import {tr} from "../preferences/translator";
import {useUi} from "./ui";
import {useWorkspace} from "./workspace";

/** 只保留最后一次消息加载，避免快速切换会话时旧响应覆盖新状态。 */
let messageLoad = 0;

interface SendOptions {
  onApprovalRequired?: (tool: string) => void;
}

/** 执行日志里单条记录的字段分隔符，ChatPanel 依赖同一约定还原。 */
const LOG_SEP = "\t";

/** 执行日志总量上限：超出后丢弃最旧的记录，只保留尾部，避免长输出拖垮浏览器。 */
const STREAM_LOG_LIMIT = 20000;

export interface StreamLog {
  /** stdout 或 stderr */
  stream: string;
  tool: string;
  text: string;
}

/** 把一条执行日志序列化成 streamLogs 里的字符串。 */
export function encodeStreamLog(tool: string, stream: string, text: string): string {
  return [stream, tool, text].join(LOG_SEP);
}

/** 还原一条执行日志；正文里可能含制表符，所以只拆前两个字段。 */
export function decodeStreamLog(entry: string): StreamLog {
  const parts = entry.split(LOG_SEP);
  return {
    stream: parts[0] ?? "",
    tool: parts[1] ?? "",
    text: parts.slice(2).join(LOG_SEP),
  };
}

/**
 * 追加一段执行输出。
 * 同一工具的连续输出会合并成一条记录，既方便渲染，也能压住记录条数；
 * 累计字符数超过上限时丢掉最旧的记录，单条超限时截断它的正文并保留尾部。
 */
function appendStreamLog(entries: string[], tool: string, stream: string, text: string): string[] {
  if (!text) return entries;
  const parsed = entries.map(decodeStreamLog);
  const last = parsed.length ? parsed[parsed.length - 1] : null;
  if (last && last.stream === stream && last.tool === tool) {
    parsed[parsed.length - 1] = {...last, text: last.text + text};
  } else {
    parsed.push({stream, tool, text});
  }
  // 只统计正文长度，头部那点开销可以忽略。
  let total = 0;
  for (const item of parsed) total += item.text.length;
  let head = 0;
  while (total > STREAM_LOG_LIMIT && head < parsed.length - 1) {
    total -= parsed[head].text.length;
    head += 1;
  }
  const kept = parsed.slice(head);
  // 只剩一条记录时它自己就超限了，截断这一条并保留尾部。
  if (total > STREAM_LOG_LIMIT) {
    const lastIndex = kept.length - 1;
    const excess = total - STREAM_LOG_LIMIT;
    kept[lastIndex] = {...kept[lastIndex], text: kept[lastIndex].text.slice(excess)};
  }
  return kept.map((item) => encodeStreamLog(item.tool, item.stream, item.text));
}

interface ChatState {
  conversations: Conversation[];
  conversation: Conversation | null;
  messages: Message[];
  messagesLoading: boolean;
  messagesFailed: boolean;
  input: string;
  busy: boolean;
  pendingText: string;
  streamText: string;
  streamTools: string[];
  /** 工具结果的完整载荷：渲染宿主要拿到原始返回值才能画表格/键值表。 */
  streamToolResults: ToolResultEntry[];
  streamLogs: string[];
  loadedAgentId: string | null;
  load: (agentId: string, focus?: Conversation | null) => Promise<void>;
  open: (conversation: Conversation) => Promise<void>;
  create: (mode?:"ask"|"plan"|"craft") => Promise<void>;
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
  messagesLoading: false,
  messagesFailed: false,
  input: "",
  busy: false,
  pendingText: "",
  streamText: "",
  streamTools: [],
  streamToolResults: [],
  streamLogs: [],
  loadedAgentId: null,

  load: async (agentId, focus = null) => {
    const token = ++messageLoad;
    set({loadedAgentId: agentId, conversations: focus ? [focus] : [], conversation: null,
      messages: [], messagesLoading: Boolean(focus), messagesFailed: false});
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
      if (token === messageLoad) {
        set({messagesLoading: false, messagesFailed: Boolean(focus)});
        useUi.getState().handle(error);
      }
    }
  },

  open: async (target) => {
    const token = ++messageLoad;
    set({conversation: target, messages: [], messagesLoading: true, messagesFailed: false});
    try {
      const page = await api.messages(target.id);
      if (token === messageLoad) set({messages: page.items});
    } catch (error) {
      if (token === messageLoad) {
        set({messagesFailed: true});
        useUi.getState().handle(error);
      }
    } finally {
      if (token === messageLoad) set({messagesLoading: false});
    }
  },

  create: async (mode) => {
    const agent = useWorkspace.getState();
    const id = agent.activeAgentId;
    if (!id) return;
    try {
      const created = mode ? await api.createConversation(id,mode) : await api.createConversation(id);
      if (useWorkspace.getState().activeAgentId !== id) return;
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
      streamToolResults: [],
      streamLogs: [],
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
        onToolResult: (tool, status, result, renderer) => {
          set((current) => ({
            streamTools: [...current.streamTools, `${tool}:${status}`],
            streamToolResults: [...current.streamToolResults, {tool, status, result, renderer: renderer ?? ""}],
          }));
        },
        onToolLog: (tool, stream, text) =>
          set((current) => ({streamLogs: appendStreamLog(current.streamLogs, tool, stream, text)})),
        onCompleted: applyCompleted,
        onApprovalRequired: (_approvalId, tool) => {
          if (!options?.onApprovalRequired) ui.setNotice(tr("等待人工审批"));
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
      // 工具结果**不在这里清空**：运行结束后用户还要能回看结果。
      // 它在下一次 send 起手或 reset 时才清。
      set({busy: false, pendingText: "", streamText: "", streamTools: [], streamLogs: []});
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
        conversation: state.conversation?.id === updated.id ? updated : state.conversation,
        conversations: state.conversations.map((item) => (item.id === updated.id ? updated : item)),
      }));
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  setInput: (value) => set({input: value}),

  reset: () => {
    ++messageLoad;
    set({
      conversations: [],
      conversation: null,
      messages: [],
      messagesLoading: false,
      messagesFailed: false,
      input: "",
      busy: false,
      pendingText: "",
      streamText: "",
      streamTools: [],
      streamToolResults: [],
      streamLogs: [],
      loadedAgentId: null,
    });
  },
}));
