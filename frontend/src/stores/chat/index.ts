import {create} from "zustand";
import {ApiError, api, request, resumeRunStream, sendMessageStream, tokenStore} from "../../api";
import {
  deskFor,
  forgetDesk,
  notifyRun,
  patchDesk,
  prepareTask,
  takeNext,
} from "../../features/chat/tasks/taskState";
import {deskOwner} from "../../features/chat/tasks/taskState";
import {withLocks} from "../../features/chat/conversation/conversationHelpers";
import {instructions} from "../../features/chat/workspace/projectState";
import type {StreamHandlers} from "../../api";
import type {
  Conversation,
  KnowledgeDocumentMetadata,
  Message,
  SlashCommandSpec,
  ToolResultEntry,
} from "../../types";
import {matchSlashCommand, slashCommandArgs} from "../../features/chat/slash/slashCommands";
import {sendMessageOverWs} from "../../features/chat/transport/wsTransport";
import {tr} from "../../preferences/translator";
import {useUi} from "../ui";
import {useWorkspace} from "../workspace";

/** 只保留最后一次消息加载，避免快速切换会话时旧响应覆盖新状态。 */
let messageLoad = 0;

/**
 * WS 通道是否可用。
 *
 * 两个条件都要满足：
 * 1. 服务端开了 `WS_ENABLED`（部署属性，从 `GET /version` 的 `ws_enabled` 读）；
 * 2. 前端手里**有 token**——WS 握手的凭据只能走 query，
 *    而 cookie 会话模式下前端**故意不把 token 存进 sessionStorage**
 *    （那正是 cookie 会话要消掉的 XSS 窃取面）。
 *
 * 结果进程内缓存一次：这是部署属性，运行期不会变。
 */
let wsTransport: boolean | null = null;
async function wsTransportAvailable(): Promise<boolean> {
  if (wsTransport !== null) return wsTransport;
  try {
    // cookie 会话模式下前端**故意不存 token**，握手无凭据可用 → 直接走 SSE。
    if (!tokenStore.get()) {
      wsTransport = false;
      return false;
    }
    // 服务端开了 WS 才用；读不到部署信息就按「没有 WS」处理，不影响聊天。
    wsTransport = (await api.version()).ws_enabled;
  } catch {
    wsTransport = false;
  }
  return wsTransport;
}

/**
 * 测试用：清掉 WS 通道的缓存。
 *
 * 部署属性在运行期不会变，所以正常路径不需要这个；
 * 但测试里要能分别验证「开」与「关」两条分支。
 */
export function resetWsTransportCache(): void {
  wsTransport = null;
}

interface SendOptions {
  replayText?: string;
  artifactIds?: readonly string[];
  onApprovalRequired?: (tool: string, approvalId: string) => void;
}

/** 执行日志里单条记录的字段分隔符，ChatPanel 依赖同一约定还原。 */
const LOG_SEP = "\t";

/** 执行日志总量上限：超出后丢弃最旧的记录，只保留尾部，避免长输出拖垮浏览器。 */
const STREAM_LOG_LIMIT = 20000;

/** The backend paginates messages, so restoring a conversation must follow every page. */
const MESSAGE_PAGE_SIZE = 200;

async function loadAllMessages(conversationId: string): Promise<Message[]> {
  const messages: Message[] = [];
  let offset = 0;
  while (true) {
    const page = await api.messages(conversationId, offset, MESSAGE_PAGE_SIZE);
    messages.push(...page.items);
    offset += page.items.length;
    if (page.items.length < MESSAGE_PAGE_SIZE || offset >= page.total) return messages;
  }
}

/** 服务端斜杠命令的结果卡片：正文 + 结构化数据，随会话切换清空。 */
export interface SlashResult {
  id: string;
  command: string;
  title: string;
  content: string;
  data: Record<string, unknown> | null;
  createdAt: string;
}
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
  runningAgentIds: string[];
  pendingText: string;
  runStartedAt: number | null;
  recoverableRunId: string | null;
  runProgress: import("../../client/runProgress").RunProgress | null;
  streamText: string;
  /** 运行中模型的思考增量：只用于实时展示，运行结束即清空。 */
  streamReasoning: string;
  streamTools: string[];
  /** 工具结果的完整载荷：渲染宿主要拿到原始返回值才能画表格/键值表。 */
  streamToolResults: ToolResultEntry[];
  streamLogs: string[];
  /** 正在执行的服务端斜杠命令（用于显示进度）。 */
  slashRunning: string | null;
  /** 斜杠命令的结果卡片：单独存放，**不进 messages 表**（切会话即清空）。 */
  slashResults: SlashResult[];
  loadedAgentId: string | null;
  load: (agentId: string, focus?: Conversation | null) => Promise<void>;
  open: (conversation: Conversation, failureContext?: string) => Promise<void>;
  create: (
    mode?: "ask" | "plan" | "craft",
    options?: {
      model?: string;
      knowledge_base_ids?: string[];
      knowledge_filters?: KnowledgeDocumentMetadata;
      task_template_id?: string;
    },
  ) => Promise<void>;
  remove: (conversation: Conversation) => Promise<void>;
  send: (files?: readonly File[], options?: SendOptions) => Promise<boolean>;
  activeRun: {conversationId: string; id: string; userMessageId?: string} | null;
  stopping: boolean;
  interruptedReply: {
    conversationId: string;
    prompt: string;
    partial: string;
    draftId?: string;
    reasoning?: string;
    logs?: string[];
    progress?: ChatState["runProgress"];
    message: string;
    logLookup?: string;
    timeoutRunId?: string;
    runId?: string;
    actionLabel?: string;
    retry?: () => void;
  } | null;
  stop: () => Promise<void>;
  /** 执行一条服务端斜杠命令，结果落成一张卡片。 */
  executeSlash: (spec: SlashCommandSpec, args?: string) => Promise<boolean>;
  /** 清空命令结果卡片（切会话时用）。 */
  clearSlashResults: () => void;
  /** 关掉一张卡片。 */
  removeSlashResult: (id: string) => void;
  fork: () => Promise<void>;
  forking: boolean;
  forkRetryAt: number;
  changeMode: (mode: "ask" | "plan" | "craft") => Promise<void>;
  /** 切换本会话的模型；空串表示回到跟随 Agent。 */
  changeModel: (model: string) => Promise<void>;
  renameConversation: (id: string, title: string) => Promise<void>;
  /** 覆盖本会话绑定的知识库列表。 */
  changeKnowledgeBases: (ids: string[]) => Promise<void>;
  changeKnowledgeFilters: (filters: KnowledgeDocumentMetadata) => Promise<void>;
  setInput: (value: string) => void;
  pendingPrompt: string;
  setPendingPrompt: (value: string) => void;
  pendingTaskId: string;
  setPendingTaskId: (value: string) => void;
  reset: () => void;
}

function idleRun() {
  return {
    recoverableRunId: null,
    busy: false,
    activeRun: null,
    stopping: false,
    pendingText: "",
    runStartedAt: null,
    runProgress: null,
    streamText: "",
    streamReasoning: "",
    streamTools: [],
    streamToolResults: [],
    streamLogs: [],
    interruptedReply: null,
    slashRunning: null,
  };
}

type RunView = Pick<ChatState, keyof ReturnType<typeof idleRun>>;

const runs = new Map<string, RunView>();
const runningAgentsByConversation = new Map<string, string>();
const agentViews = new Map<string, Conversation | null>();
const drafts = new Map<string, string>();

function draftKey(agentId: string | null, conversation: Conversation | null) {
  return conversation ? `conversation:${conversation.id}` : `agent:${agentId ?? ""}`;
}

function rememberDraft(state: ChatState) {
  const key = draftKey(state.loadedAgentId, state.conversation);
  if (state.input) drafts.set(key, state.input);
  else drafts.delete(key);
}

function patchRun(id: string, run: RunView, patch: Partial<RunView>) {
  if (runs.get(id) !== run) return;
  Object.assign(run, patch);
  const visible = useChat.getState().conversation?.id === id ? patch : {};
  if (patch.busy === false && runningAgentsByConversation.delete(id)) {
    useChat.setState({...visible, runningAgentIds: runningAgentIds()});
  } else if (useChat.getState().conversation?.id === id) {
    useChat.setState(visible);
  }
}

function runningAgentIds() {
  return [...new Set(runningAgentsByConversation.values())];
}

function runNotice(id: string, rid: string, kind: "succeeded" | "failed" | "waiting_approval" | "cancelled") {
  const text =
    kind === "succeeded"
      ? tr("任务已完成")
      : kind === "waiting_approval"
        ? tr("等待人工审批")
        : kind === "cancelled"
          ? tr("任务已停止")
          : tr("任务执行失败");
  if (useChat.getState().conversation?.id !== id) {
    const title = useChat.getState().conversations.find((c) => c.id === id)?.title;
    useUi.getState().setNotice(title ? `${title} · ${text}` : text);
  }
  notifyRun(rid, text);
}

function detachUnavailableRun(id: string, view: RunView) {
  if (runs.get(id) !== view || !view.activeRun) return;
  const {id: logLookup} = view.activeRun;
  if (deskFor(id).queue.length) patchDesk(id, {paused: true});
  runs.delete(id);
  runningAgentsByConversation.delete(id);
  useChat.setState({
    runningAgentIds: runningAgentIds(),
    ...(useChat.getState().conversation?.id === id && {
      ...idleRun(),
      streamToolResults: view.streamToolResults,
      interruptedReply: {
        conversationId: id,
        prompt: view.pendingText,
        partial: view.streamText,
        logLookup,
        message: tr("当前节点找不到该任务，已停止等待。请查看运行日志确认结果。"),
      },
    }),
  });
}

export async function resumeCheckpoint(target: Conversation, runId: string) {
  const id = target.id;
  const current = useChat.getState();
  if (current.conversation?.id !== id || current.busy || current.recoverableRunId !== runId) return;
  const view: RunView = {
    ...idleRun(),
    busy: true,
    activeRun: {id: runId, conversationId: id},
    runStartedAt: Date.now(),
  };
  runs.set(id, view);
  runningAgentsByConversation.set(id, target.agent_id);
  useChat.setState({...view, runningAgentIds: runningAgentIds()});
  try {
    // The recovery endpoint waits for the resumed task to finish.
    await request(`/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(runId)}/recover`, {
      method: "POST",
    });
    if (runs.get(id) !== view) return;
    patchRun(id, view, idleRun());
    if (useChat.getState().conversation?.id === id) await useChat.getState().open(target);
  } catch (error) {
    patchRun(id, view, {...idleRun(), recoverableRunId: runId});
    useUi.getState().handle(error);
  }
}

/** Reconnect to the existing server task. Never re-submit the prompt or replay a queued write. */
export async function reconnectBackground(target: Conversation, keyId: string) {
  const id = target.id;
  const epoch = messageLoad;
  const prior = runs.get(id);
  if (!keyId || prior?.busy || useChat.getState().conversation?.id !== id) return;
  const stale = () =>
    epoch !== messageLoad || runs.get(id) !== prior || useChat.getState().conversation?.id !== id;
  const page = await api.runs({conversation_id: id, status: "running", limit: 10});
  const active = page.items.find(
    (r) => r.conversation_id === id && r.key_id === keyId && r.status === "running",
  );
  if (stale()) return;
  if (!active) {
    const failedPage = await api.runs({conversation_id: id, limit: 1});
    const failed = failedPage.items.find(
      (r) => r.conversation_id === id && r.key_id === keyId && r.status === "failed",
    );
    if (stale()) return;
    if (failed) {
      let recoverable = false;
      try {
        const gate = await request<{state: string}>(
          `/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(failed.id)}/pause`,
        );
        if (stale()) return;
        recoverable = gate.state === "recoverable";
      } catch {
        // 探活失败按「没有可恢复断点」处理，不影响正常打开会话。
      }
      if (stale()) return;
      const cached = prior?.interruptedReply?.runId === failed.id ? prior : undefined;
      const timedOut =
        failed.error_code === "model_timeout" ||
        (["model_unavailable", "model_provider_error"].includes(failed.error_code ?? "") &&
          /超时|总截止时间|timed? out|deadline|timeout/i.test(failed.error_message ?? ""));
      const timeoutDetail = (failed.error_message || tr("模型响应超时")).replace(/[。.!！]+$/, "");
      const view: RunView = {
        ...(cached ?? idleRun()),
        recoverableRunId: recoverable ? failed.id : null,
        interruptedReply: cached?.interruptedReply ?? {
          conversationId: id,
          runId: failed.id,
          prompt: "",
          partial: "",
          message: timedOut
            ? tr("{0}。请在输入框发送消息，继续任务。", timeoutDetail)
            : failed.error_message || tr("运行失败"),
          progress: {turn: failed.iterations ?? 0},
          logLookup: failed.id,
          timeoutRunId: timedOut ? failed.id : undefined,
        },
      };
      runs.set(id, view);
      useChat.setState(view);
      return;
    }
    if (failedPage.items.length && prior?.interruptedReply?.runId) {
      patchRun(id, prior, idleRun());
      return;
    }
    if (prior?.recoverableRunId) patchRun(id, prior, {recoverableRunId: null});
    else if (useChat.getState().recoverableRunId) useChat.setState({recoverableRunId: null});
    return;
  }
  if (deskFor(id).queue.length) patchDesk(id, {paused: true});
  const pausePath = `/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(active.id)}/pause`;
  let gate: {state: string} | undefined;
  try {
    gate = await request<{state: string}>(pausePath);
  } catch {
    // The background monitor retries transient failures and confirms missing workers.
  }
  if (stale()) return;
  if (gate?.state === "recoverable") {
    useChat.setState({recoverableRunId: active.id});
    return;
  }
  const view: RunView = {
    ...idleRun(),
    busy: true,
    activeRun: {id: active.id, conversationId: id},
    runStartedAt: Date.parse(active.started_at) || Date.now(),
  };
  runs.set(id, view);
  runningAgentsByConversation.set(id, target.agent_id);
  useChat.setState({...view, runningAgentIds: runningAgentIds()});
  let failures = 0;
  let unavailable = false;
  while (runs.get(id) === view && view.busy) {
    try {
      const {items} = await api.runs({conversation_id: id, q: active.id, limit: 1});
      if (runs.get(id) !== view) return;
      const row = items.find((r) => r.id === active.id);
      if (!row) throw new Error("Run unavailable");
      if (row.status !== "running") {
        const succeeded = row.status === "succeeded";
        const pending = row.status === "waiting_approval";
        const terminal = pending
          ? "waiting_approval"
          : succeeded
            ? "succeeded"
            : row.status === "cancelled"
              ? "cancelled"
              : "failed";
        runNotice(id, row.id, terminal);
        if (succeeded && (await recoverCompletedRun(row.id))) return;
        if (runs.get(id) !== view) return;
        patchRun(id, view, {
          ...idleRun(),
          interruptedReply:
            succeeded || pending
              ? null
              : {
                  conversationId: id,
                  prompt: "",
                  partial: "",
                  message: row.error_message || row.status,
                  logLookup: row.id,
                },
        });
        if (useChat.getState().conversation?.id === id) await useChat.getState().open(target);
        return;
      }
      // A persisted running row can outlive its worker. The pause probe also recognizes recoverable runs.
      try {
        const status = gate ?? (await request<{state: string}>(pausePath));
        gate = undefined;
        if (status?.state === "recoverable") {
          patchRun(id, view, {...idleRun(), recoverableRunId: active.id});
          return;
        }
        unavailable = false;
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) {
          if (unavailable) return detachUnavailableRun(id, view);
          unavailable = true;
        } else {
          unavailable = false;
        }
      }
      if (view.runProgress?.turn !== row.iterations)
        patchRun(id, view, {runProgress: {turn: row.iterations}});
      failures = 0;
    } catch {
      if (++failures >= 3) {
        patchRun(id, view, {
          ...idleRun(),
          interruptedReply: {
            conversationId: id,
            prompt: "",
            partial: "",
            logLookup: active.id,
            message: tr("无法确认后台任务状态，请先查看运行日志。"),
          },
        });
        return;
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 4000));
  }
}

/** Restore only a confirmed final message pair. Ignore late frames from the stalled connection. */
export async function recoverCompletedRun(runId: string) {
  const current = useChat.getState();
  const id = current.conversation?.id;
  if (!id || current.activeRun?.id !== runId) return false;
  const run = runs.get(id);
  if (!run || run.activeRun?.id !== runId) return false;
  let restored = false;
  await resumeRunStream(runId, {
    onCompleted: ({run_id, user_message, assistant_message}) => {
      const state = useChat.getState();
      if (
        run_id !== runId ||
        state.conversation?.id !== id ||
        state.activeRun?.id !== runId ||
        runs.get(id) !== run ||
        user_message.conversation_id !== id ||
        assistant_message.conversation_id !== id
      )
        return;
      const replace = new Set([runId, user_message.id, assistant_message.id]);
      runs.delete(id);
      runningAgentsByConversation.delete(id);
      if (deskFor(id).queue.length) patchDesk(id, {paused: true});
      useChat.setState({
        ...idleRun(),
        runningAgentIds: runningAgentIds(),
        messages: [...state.messages.filter((m) => !replace.has(m.id)), user_message, assistant_message],
        streamToolResults: run.streamToolResults,
      });
      restored = true;
    },
  });
  return restored;
}

export const useChat = create<ChatState>((set, get) => ({
  recoverableRunId: null,
  runningAgentIds: [],
  activeRun: null,
  stopping: false,
  interruptedReply: null,
  stop: async () => {
    const {activeRun, stopping} = get();
    if (!activeRun || stopping) return;
    const run = runs.get(activeRun.conversationId);
    if (!run) return;
    patchRun(activeRun.conversationId, run, {stopping: true});
    try {
      await api.cancelChatRun(activeRun.conversationId, activeRun.id);
    } catch (error) {
      if (run.activeRun === activeRun && runs.get(activeRun.conversationId) === run) {
        if (error instanceof ApiError && error.status === 404) {
          detachUnavailableRun(activeRun.conversationId, run);
          return;
        }
        patchRun(activeRun.conversationId, run, {stopping: false});
        useUi.getState().handle(error);
      }
    }
  },
  conversations: [],
  conversation: null,
  messages: [],
  messagesLoading: false,
  messagesFailed: false,
  input: "",
  pendingPrompt: "",
  pendingTaskId: "",
  busy: false,
  pendingText: "",
  runStartedAt: null,
  runProgress: null,
  streamText: "",
  streamReasoning: "",
  streamTools: [],
  streamToolResults: [],
  streamLogs: [],
  slashRunning: null,
  slashResults: [],
  loadedAgentId: null,

  load: async (agentId, focus = null) => {
    const token = ++messageLoad;
    const previous = get();
    rememberDraft(previous);
    if (previous.loadedAgentId) {
      agentViews.set(previous.loadedAgentId, previous.conversation);
    }
    const target = focus ?? agentViews.get(agentId) ?? null;
    if (
      previous.conversation &&
      previous.conversation.id !== target?.id &&
      deskFor(previous.conversation.id).queue.length
    ) {
      patchDesk(previous.conversation.id, {paused: true});
    }
    const pending = previous.pendingPrompt;
    set({
      ...(target ? (runs.get(target.id) ?? idleRun()) : idleRun()),
      loadedAgentId: agentId,
      conversations: target ? [target] : [],
      conversation: target,
      input: pending && !target ? pending : (drafts.get(draftKey(agentId, target)) ?? ""),
      pendingPrompt: target ? pending : "",
      messages: [],
      slashResults: [],
      messagesLoading: Boolean(target),
      messagesFailed: false,
    });
    try {
      const page = await api.conversations(agentId);
      if (token !== messageLoad || get().loadedAgentId !== agentId) return;
      const currentTarget = page.items.find((item) => item.id === target?.id) ?? target;
      const items =
        currentTarget && !page.items.some((item) => item.id === currentTarget.id)
          ? [currentTarget, ...page.items]
          : page.items;
      set({conversations: items});
      if (currentTarget) {
        await get().open(currentTarget);
      }
    } catch (error) {
      if (token === messageLoad) {
        set({messagesLoading: false, messagesFailed: Boolean(target)});
        useUi.getState().handle(error);
      }
    }
  },

  open: async (target, failureContext) => {
    const previous = get();
    if (previous.loadedAgentId && previous.loadedAgentId !== target.agent_id) return;
    if (
      previous.conversation &&
      previous.conversation.id !== target.id &&
      deskFor(previous.conversation.id).queue.length
    ) {
      patchDesk(previous.conversation.id, {paused: true});
    }
    rememberDraft(previous);
    const token = ++messageLoad;
    // 换会话就清掉命令结果：上一个会话的卡片留在新会话里只会让人困惑。
    set({
      ...(runs.get(target.id) ?? idleRun()),
      conversation: target,
      input: drafts.get(draftKey(target.agent_id, target)) ?? "",
      messages: [],
      slashResults: [],
      messagesLoading: true,
      messagesFailed: false,
    });
    try {
      const messages = await loadAllMessages(target.id);
      if (token === messageLoad) {
        set((current) => ({
          messages: [
            ...messages.filter(
              (item) => item.conversation_id === target.id && item.id !== current.activeRun?.id,
            ),
            ...current.messages.filter((item) => !messages.some((saved) => saved.id === item.id)),
          ],
        }));
      }
    } catch (error) {
      if (token === messageLoad) {
        set({messagesFailed: true});
        useUi.getState().handle(error, failureContext ?? tr("加载会话消息"));
      }
    } finally {
      if (token === messageLoad) set({messagesLoading: false});
    }
  },

  create: async (mode, options) => {
    const agent = useWorkspace.getState();
    const id = agent.activeAgentId;
    if (!id) return;
    try {
      const pendingTaskId = get().pendingTaskId;
      const created = await api.createConversation(id, mode, {
        ...options,
        ...(options?.task_template_id || !pendingTaskId ? {} : {task_template_id: pendingTaskId}),
      });
      if (useWorkspace.getState().activeAgentId !== id) return;
      const current = get();
      const carryDraft = !current.conversation && current.loadedAgentId === id;
      if (carryDraft && current.input) drafts.set(draftKey(id, created), current.input);
      set((state) => ({conversations: [created, ...state.conversations]}));
      if (pendingTaskId) set({pendingTaskId: ""});
      const opening = get().open(created);
      if (carryDraft) drafts.delete(draftKey(id, null));
      await opening;
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  remove: async (target) => {
    if (runs.get(target.id)?.busy) return;
    try {
      await api.deleteConversation(target.id);
      forgetDesk(target.id);
      runs.delete(target.id);
      drafts.delete(draftKey(target.agent_id, target));
      const state = get();
      const remaining = state.conversations.filter((item) => item.id !== target.id);
      if (state.conversation?.id !== target.id) {
        set({conversations: remaining});
        return;
      }
      ++messageLoad;
      set({
        ...idleRun(),
        conversations: remaining,
        conversation: null,
        input: drafts.get(draftKey(state.loadedAgentId, null)) ?? "",
        messages: [],
        messagesLoading: false,
        messagesFailed: false,
        slashResults: [],
        slashRunning: null,
        streamText: "",
        streamTools: [],
        streamToolResults: [],
        streamLogs: [],
      });
      if (remaining[0]) await get().open(remaining[0]);
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  send: async (files = [], options) => {
    const state = get();
    const replayText = options?.replayText;
    let text = (replayText ?? state.input).trim();
    const conversation = state.conversation;
    const artifactIds = options?.artifactIds;
    if (!conversation || (!text && !files.length && !artifactIds?.length) || state.busy) return false;
    const command =
      replayText !== undefined || files.length || artifactIds?.length ? undefined : matchSlashCommand(text);
    // 服务端命令不回模型：执行一次命令，把结果作为卡片挂到会话里。
    if (command?.action === "server") {
      set({input: ""});
      return get().executeSlash(command, slashCommandArgs(text));
    }
    const conversationId = conversation.id;
    if (!command) {
      try {
        const prefix = instructions(deskOwner(), conversation.agent_id, conversationId);
        if (prefix && !text.startsWith(prefix)) text = prefix + text;
        text = withLocks(deskOwner(), conversationId, text);
      } catch {
        useUi.getState().setError(tr("无法读取本机项目要求，请检查浏览器存储。"));
        return false;
      }
    }
    if (replayText === undefined) text = prepareTask(conversationId, text);
    const ui = useUi.getState();
    const run: RunView = {
      ...idleRun(),
      busy: true,
      interruptedReply: null,
      runStartedAt: Date.now(),
      runProgress: null,
      pendingText: [text, ...files.map((file) => file.name)].filter(Boolean).join("\n"),
      streamText: "",
      streamTools: [],
      streamToolResults: [],
      streamLogs: [],
    };
    runs.set(conversationId, run);
    runningAgentsByConversation.set(conversationId, conversation.agent_id);
    set({...run, runningAgentIds: runningAgentIds(), ...(replayText === undefined && {input: ""})});
    const updateRun = (patch: Partial<RunView>) => patchRun(conversationId, run, patch);
    ui.clearError();

    let runId = "";
    let settled = false;
    let delivered = false;
    let failed = false;
    let reachedLimit: {reason: string; limit: number} | null = null;
    const refreshConversation = async () => {
      const withFreshTitle = (item: Conversation, updated: Conversation) =>
        item.title === conversation.title ? updated : {...updated, title: item.title};
      try {
        const updated = await api.conversation(conversationId);
        set((current) => ({
          conversation:
            current.conversation?.id === conversationId
              ? withFreshTitle(current.conversation, updated)
              : current.conversation,
          conversations: current.conversations.map((item) =>
            item.id === conversationId ? withFreshTitle(item, updated) : item,
          ),
        }));
      } catch {
        // The messages are already delivered. A transient title refresh
        // failure must not turn a successful chat run into an error.
      }
    };
    const applyCompleted = (payload: {user_message: Message; assistant_message: Message}) => {
      if (
        payload.user_message.conversation_id !== conversationId ||
        payload.assistant_message.conversation_id !== conversationId
      )
        return;
      settled = true;
      delivered = true;
      if (runs.get(conversationId) !== run) return;
      if (!reachedLimit) runNotice(conversationId, runId, "succeeded");
      if (get().conversation?.id === conversationId) {
        set((current) => ({
          messages: [
            ...current.messages,
            ...[payload.user_message, payload.assistant_message].filter(
              (item) => !current.messages.some((saved) => saved.id === item.id),
            ),
          ],
        }));
      }
      void refreshConversation();
      if (reachedLimit && runs.get(conversationId) === run) {
        const limit = reachedLimit;
        updateRun({
          interruptedReply: {
            conversationId,
            prompt: "",
            partial: "",
            message:
              limit.reason === "iterations"
                ? tr("本次运行已达到 {0} 轮上限并停止。是否继续执行未完成的任务？", limit.limit)
                : tr("本次运行已达到限制并停止。是否继续执行未完成的任务？"),
            actionLabel: tr("继续执行"),
            retry: () => {
              if (get().conversation?.id === conversationId) {
                void get().send([], {
                  replayText: tr("请继续执行之前未完成的任务，从上次停止处继续，不要重复已经完成的工作。"),
                });
              }
            },
          },
        });
      }
    };

    const handlers: StreamHandlers = {
      onStarted: (id, userMessageId) => {
        runId = id;
        updateRun({activeRun: {conversationId, id, userMessageId}});
      },
      onDelta: (chunk) =>
        updateRun({
          streamText: run.streamText + chunk,
          runProgress: run.runProgress && {...run.runProgress, output: "answer"},
        }),
      onReasoningDelta: (chunk) =>
        updateRun({
          streamReasoning: run.streamReasoning + chunk,
          runProgress: run.runProgress && {...run.runProgress, output: "reasoning"},
        }),
      onRetryWait: (retry) => updateRun({runProgress: {...(run.runProgress ?? {turn: 0}), retry}}),
      onModelTurn: (turn, capabilities) =>
        updateRun({runProgress: {turn, capabilities, turnStartedAt: Date.now()}}),
      onToolCall: (tool) =>
        updateRun({
          runProgress: {turn: run.runProgress?.turn ?? 0, capabilities: run.runProgress?.capabilities, tool},
          streamTools: [...run.streamTools, tool],
        }),
      onToolResult: (tool, status, result, renderer, error) => {
        updateRun({
          streamTools: [...run.streamTools, `${tool}:${status}`],
          runProgress: {
            turn: run.runProgress?.turn ?? 0,
            capabilities: run.runProgress?.capabilities,
            tool,
            status,
          },
          streamToolResults: [
            ...run.streamToolResults,
            {
              tool,
              status,
              completedAt: Date.now(),
              result,
              renderer: renderer ?? "",
              errorCode: error?.code ?? "",
              errorMessage: error?.message ?? "",
            },
          ],
        });
      },
      onToolLog: (tool, stream, text) =>
        updateRun({streamLogs: appendStreamLog(run.streamLogs, tool, stream, text)}),
      onLimitReached: (reason, _used, limit) => {
        reachedLimit = {reason, limit};
      },
      onCompleted: applyCompleted,
      onApprovalRequired: (approvalId, tool) => {
        if (!settled && runs.get(conversationId) === run)
          runNotice(conversationId, runId, "waiting_approval");
        settled = true;
        // Approval can end the stream without a completed message pair.
        const id = run.activeRun?.userMessageId;
        if (id && runs.get(conversationId) === run && get().conversation?.id === conversationId) {
          set((current) =>
            current.messages.some((message) => message.id === id)
              ? current
              : {
                  messages: [
                    ...current.messages,
                    {
                      id,
                      conversation_id: conversationId,
                      role: "user",
                      content: run.pendingText,
                      created_at: new Date(run.runStartedAt ?? Date.now()).toISOString(),
                    },
                  ],
                },
          );
        }
        if (!options?.onApprovalRequired) ui.setNotice(tr("等待人工审批"));
        options?.onApprovalRequired?.(tool, approvalId);
      },
      onError: (code, message, resumable) => {
        if (!settled && runs.get(conversationId) === run)
          runNotice(conversationId, runId, code === "run_cancelled" ? "cancelled" : "failed");
        settled = true;
        failed = true;
        const timedOut =
          code === "model_timeout" ||
          (["model_unavailable", "model_provider_error"].includes(code) &&
            /超时|总截止时间|timed? out|deadline|timeout/i.test(message));
        updateRun({
          recoverableRunId: resumable && runId ? runId : null,
          interruptedReply: {
            conversationId,
            prompt: run.pendingText,
            partial: run.streamText,
            // The interruption card suppresses text already shown in the transcript.
            draftId: run.streamText ? runId || undefined : run.activeRun?.userMessageId,
            logLookup: message.match(/\breq_[a-zA-Z0-9_-]+\b/)?.[0] ?? (runId || undefined),
            timeoutRunId: timedOut && runId ? runId : undefined,
            message: timedOut
              ? tr(
                  "{0}。请在输入框发送消息，继续任务。",
                  (message || tr("模型响应超时")).replace(/[。.!！]+$/, ""),
                )
              : code === "run_cancelled"
                ? tr("任务已停止")
                : message || code,
            retry:
              timedOut || code === "replay_failed" || run.streamTools.length > 0
                ? undefined
                : () => {
                    if (get().conversation?.id === conversationId) {
                      void get().send(files, {...options, replayText: text});
                    }
                  },
          },
        });
      },
    };

    try {
      // 传输通道：**SSE 始终是主通道**。WS 要服务端开了 WS_ENABLED、
      // 且前端手里有 token（cookie 会话模式下故意不存 token）才用。
      if (await wsTransportAvailable()) {
        await sendMessageOverWs({
          conversationId,
          content: text,
          token: tokenStore.get(),
          handlers,
          files,
          artifactIds,
        });
      } else {
        await sendMessageStream(conversationId, text, handlers, files, artifactIds);
      }
      if (runId && !settled) throw new Error("Incomplete stream");
      return !failed;
    } catch (error) {
      if (runs.get(conversationId) !== run) return false;
      // 网络中断：服务端会把这次运行跑完，用回放接口把最终结果取回来。
      if (settled) return !failed;
      if (runId && (!(error instanceof ApiError) || error.status === 0)) {
        // Only replay the existing run. Resending the prompt could repeat a write.
        let detail = tr("回复中断，已保留收到的内容。");
        let resumable = false;
        for (let attempt = 0; attempt < 3; attempt++) {
          if (attempt) await new Promise((resolve) => setTimeout(resolve, 400 * attempt));
          if (runs.get(conversationId) !== run || run.stopping) break;
          let terminal = false;
          try {
            await resumeRunStream(runId, {
              onCompleted: applyCompleted,
              onApprovalRequired: handlers.onApprovalRequired,
              onLimitReached: handlers.onLimitReached,
              onError: (code, message, canResume) => {
                terminal = true;
                detail = message || code;
                resumable = canResume === true;
              },
              onEnd: (status, reason) => {
                if (status === "running" || status === "succeeded") return;
                terminal = true;
                detail = tr("本次运行未完成：{0}{1}", status, reason ? `（${reason}）` : "");
              },
            });
          } catch (cause) {
            if (cause instanceof ApiError && cause.status > 0 && cause.status < 500) {
              terminal = true;
              detail = cause.message;
            }
          }
          if (settled) return !failed;
          if (terminal) break;
        }
        handlers.onError?.("replay_failed", detail, resumable);
        return false;
      }
      ui.handle(error);
      if (
        replayText === undefined &&
        runs.get(conversationId) === run &&
        get().conversation?.id === conversationId &&
        !get().input
      )
        set({input: text});
      return false;
    } finally {
      // 工具结果**不在这里清空**：运行结束后用户还要能回看结果。
      // 它在下一次 send 起手或 reset 时才清。
      if (!settled && run.streamText && !run.interruptedReply) {
        handlers.onError?.("stream_interrupted", tr("回复中断，已保留收到的内容。"));
      }
      const userId = run.activeRun?.userMessageId;
      if (
        failed &&
        userId &&
        runId &&
        runs.get(conversationId) === run &&
        get().conversation?.id === conversationId
      ) {
        const created_at = new Date(run.runStartedAt ?? Date.now()).toISOString();
        const retained: Message[] = [
          {id: userId, conversation_id: conversationId, role: "user", content: run.pendingText, created_at},
        ];
        if (run.streamText) {
          retained.push({
            id: runId,
            conversation_id: conversationId,
            role: "assistant",
            content: run.streamText + "\n\n> " + tr("回复未完成，以上为已生成的内容。"),
            created_at: new Date().toISOString(),
          });
        }
        set((current) => ({
          messages: [
            ...current.messages,
            ...retained.filter((item) => !current.messages.some((m) => m.id === item.id)),
          ],
        }));
      }
      updateRun({
        ...idleRun(),
        recoverableRunId: run.recoverableRunId,
        streamToolResults: run.streamToolResults,
        interruptedReply: run.interruptedReply && {
          ...run.interruptedReply,
          runId: runId || undefined,
          reasoning: run.streamReasoning,
          logs: run.streamLogs,
          progress: run.runProgress,
        },
      });
      if (runs.get(conversationId) === run && deskFor(conversationId).queue.length) {
        if (
          !delivered ||
          failed ||
          reachedLimit ||
          get().conversation?.id !== conversationId ||
          get().messagesLoading
        ) {
          patchDesk(conversationId, {paused: true});
        } else {
          const next = takeNext(conversationId);
          if (next) void get().send([], {replayText: next, onApprovalRequired: options?.onApprovalRequired});
        }
      }
    }
  },

  executeSlash: async (spec, args = "") => {
    const conversation = get().conversation;
    if (!conversation || get().busy) return false;
    const ui = useUi.getState();
    const run: RunView = {
      ...idleRun(),
      busy: true,
      slashRunning: spec.command,
      pendingText: "",
      streamText: "",
      streamTools: [],
      streamToolResults: [],
      streamLogs: [],
    };
    runs.set(conversation.id, run);
    runningAgentsByConversation.set(conversation.id, conversation.agent_id);
    set({...run, runningAgentIds: runningAgentIds()});
    ui.clearError();
    try {
      const result = await api.executeSlashCommand(spec.name, conversation.id, args);
      if (runs.get(conversation.id) !== run || get().conversation?.id !== conversation.id) return true;
      set((state) => ({
        slashResults: [
          ...state.slashResults,
          {
            id: `slash-${Date.now()}-${state.slashResults.length}`,
            command: result.command,
            title: result.title,
            content: result.content,
            data: result.data ?? null,
            createdAt: new Date().toISOString(),
          },
        ],
      }));
      return true;
    } catch (error) {
      ui.handle(error);
      return false;
    } finally {
      patchRun(conversation.id, run, {busy: false, slashRunning: null});
    }
  },

  clearSlashResults: () => set({slashResults: []}),

  removeSlashResult: (id) =>
    set((state) => ({
      slashResults: state.slashResults.filter((item) => item.id !== id),
    })),

  forking: false,
  forkRetryAt: 0,
  fork: async () => {
    const conversation = get().conversation;
    if (!conversation || get().forking || get().forkRetryAt > Date.now()) return;
    set({forking: true});
    try {
      const result = await api.forkConversation(conversation.id);
      const branch = result.conversation;
      if (get().conversation?.agent_id !== conversation.agent_id) return;
      set((state) => ({
        conversations: [branch, ...state.conversations.filter((item) => item.id !== branch.id)],
      }));
      if (get().conversation?.id === conversation.id) {
        await get().open(branch, tr("分支已创建，消息加载失败，请重新打开分支"));
        if (get().conversation?.id === branch.id && get().messagesFailed) return;
      }
      useUi
        .getState()
        .setNotice(tr("已分叉出「{0}」，复制了 {1} 条消息", result.conversation.title, result.messages));
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 429 &&
        error.retryAfter &&
        Number.isFinite(error.retryAfter)
      ) {
        set({forkRetryAt: Date.now() + error.retryAfter * 1000});
      }
      useUi.getState().handle(error, tr("创建会话分支"));
    } finally {
      set({forking: false});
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

  renameConversation: async (id, title) => {
    const updated = await api.updateConversation(id, {title});
    set((state) => ({
      conversation:
        state.conversation?.id === id ? {...state.conversation, title: updated.title} : state.conversation,
      conversations: state.conversations.map((item) =>
        item.id === id ? {...item, title: updated.title} : item,
      ),
    }));
  },

  changeModel: async (model) => {
    const conversation = get().conversation;
    // 已经是这个模型就不用发请求；空串是「取消覆盖」的合法值
    if (!conversation || (conversation.model ?? "") === model) return;
    try {
      const updated = await api.updateConversation(conversation.id, {model});
      set((state) => ({
        conversation: state.conversation?.id === updated.id ? updated : state.conversation,
        conversations: state.conversations.map((item) => (item.id === updated.id ? updated : item)),
      }));
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  changeKnowledgeBases: async (ids) => {
    const conversation = get().conversation;
    if (!conversation) return;
    const current = conversation.knowledge_base_ids ?? [];
    if (current.length === ids.length && current.every((id, index) => id === ids[index])) return;
    try {
      const updated = await api.updateConversation(conversation.id, {knowledge_base_ids: ids});
      set((state) => ({
        conversation: state.conversation?.id === updated.id ? updated : state.conversation,
        conversations: state.conversations.map((item) => (item.id === updated.id ? updated : item)),
      }));
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  changeKnowledgeFilters: async (filters) => {
    const conversation = get().conversation;
    if (!conversation) return;
    try {
      const updated = await api.updateConversation(conversation.id, {knowledge_filters: filters});
      set((state) => ({
        conversation: state.conversation?.id === updated.id ? updated : state.conversation,
        conversations: state.conversations.map((item) => (item.id === updated.id ? updated : item)),
      }));
    } catch (error) {
      useUi.getState().handle(error);
    }
  },

  setInput: (value) => set({input: value}),

  setPendingPrompt: (value) => set({pendingPrompt: value}),

  setPendingTaskId: (value) => set({pendingTaskId: value}),

  reset: () => {
    forgetDesk();
    ++messageLoad;
    runs.clear();
    runningAgentsByConversation.clear();
    agentViews.clear();
    drafts.clear();
    set({
      forkRetryAt: 0,
      ...idleRun(),
      runningAgentIds: [],
      conversations: [],
      conversation: null,
      messages: [],
      messagesLoading: false,
      messagesFailed: false,
      input: "",
      pendingPrompt: "",
      pendingTaskId: "",
      busy: false,
      pendingText: "",
      runStartedAt: null,
      runProgress: null,
      streamText: "",
      streamTools: [],
      streamToolResults: [],
      streamLogs: [],
      slashRunning: null,
      slashResults: [],
      loadedAgentId: null,
    });
  },
}));
