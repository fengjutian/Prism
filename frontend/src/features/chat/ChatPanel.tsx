import {UnstyledButton} from "@prism/ui";
import {
  Tooltip,
  Button,
  Collapse,
  Drawer,
  Empty,
  Grid,
  Input,
  Modal,
  Popconfirm,
  Spin,
  Tag,
  Heading,
} from "@prism/ui";
import {
  Bot,
  BookOpen,
  Focus,
  PanelsTopLeft,
  GitFork,
  History,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  WandSparkles,
  Wrench,
} from "lucide-react";
import {ConversationApprovals} from "../approvals/ConversationApprovals";
import {useCallback, useEffect, useRef, useState} from "react";
import {api, ApiError, request} from "../../api";
import {useWordDownload} from "./messages/useWordDownload";
import {Link} from "react-router-dom";
import {usePreferences} from "../../preferences/Preferences";
import {reconnectBackground, resumeCheckpoint, useChat} from "../../stores/chat";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useAgentsLoading, useWorkspace} from "../../stores/workspace";
import {isTauri} from "../../desktop/runtime";
import type {
  Agent,
  Artifact,
  Conversation,
  KnowledgeDocumentMetadata,
  Message,
  Run,
  ToolResultEntry,
} from "../../types";
import {QuickTools} from "./tools/QuickTools";
import {ChatComposer} from "./composer/ChatComposer";
import {
  directoryToolAccess,
  NO_DIRECTORY_TOOL_ACCESS,
  type DirectoryToolAccess,
} from "./workspace/directoryTools";
import {revokeWorkDirectory} from "./workspace/revokeWorkDirectory";
import {ToolPreflight} from "./tools/ToolPreflight";
import {WelcomeStarters} from "./conversation/WelcomeStarters";
import {AgentOverview} from "./agents/AgentOverview";
import {ResumeWork} from "./conversation/ResumeWork";
import {RunControls} from "./runs/RunControls";
import {ChatTools, RunWatch} from "./tools/ChatTools";
import {ChatToolbar} from "./tools/ChatToolbar";
import {readPosition, storePosition} from "./conversation/readingPosition";
import {patchDesk, restoreDesk} from "./tasks/taskState";
import {canvasKey} from "./workspace/projectState";
import {PauseControl, PromptPreflight} from "./runs/RunCenter";
import {ConversationHistory as RunHistory} from "./runs/ConversationHistory";
import {ConversationActivity} from "./conversation/ConversationActivity";
import {TextAssist} from "./composer/TextAssist";
import {ChatArtifacts} from "./composer/ChatArtifacts";
import {ChatMessages, ReasoningBlock, StreamLogBlock} from "./messages/ChatMessages";
import {RunFiles, RunNotice, TurnMetrics} from "./messages/RunEvidence";
import {ReplyActions} from "./messages/ReplyActions";
import {ReplyFullscreenButton} from "./messages/ReplyFullscreen";
import {ToolResultView} from "./messages/toolRenderers";
import {SlashResultCard} from "./slash/SlashResultCard";
import {ConversationHistory} from "./history/ConversationHistory";
import {loadSlashCatalog} from "./slash/slashCommands";
import "./slash/slash-card.css";
import "./history/conversation-history.css";
import "./messages/streamlog.css";
import "./chat-workspace.css";
import {ChatCanvas} from "./canvas/ChatCanvas";
import {SmartTask} from "./tasks/SmartTask";
import {CanvasFiles} from "./canvas/CanvasFiles";
import {ChatShelf} from "./conversation/ChatShelf";
import "./tasks/smart-task.css";

interface ChatPanelProps {
  activeAgent: Agent | null;
  conversations: Conversation[];
  conversation: Conversation | null;
  messages: Message[];
  input: string;
  busy: boolean;
  pendingText: string;
  preparing: boolean;
  mode: "ask" | "plan" | "craft";
  approvalId?: string;
  streamText: string;
  streamReasoning: string;
  streamTools: string[];
  streamLogs: string[];
  addConversation: () => Promise<void>;
  deleteConversation: (conversation: Conversation) => Promise<void>;
  openConversation: (conversation: Conversation) => void;
  forkCurrent: () => void;
  changeMode: (mode: "ask" | "plan" | "craft") => void;
  /** 本会话的模型覆盖；空串表示跟随 Agent。 */
  changeModel: (model: string) => void;
  /** 本会话绑定的知识库。 */
  changeKnowledgeBases: (ids: string[]) => void;
  changeKnowledgeFilters?: (filters: KnowledgeDocumentMetadata) => void | Promise<void>;
  /** 新建会话草稿上的模型/知识库（还没有会话时先存在这里）。 */
  draftModel: string;
  changeDraftModel: (model: string) => void;
  draftKnowledgeBaseIds: string[];
  changeDraftKnowledgeBases: (ids: string[]) => void;
  draftKnowledgeFilters?: KnowledgeDocumentMetadata;
  changeDraftKnowledgeFilters?: (filters: KnowledgeDocumentMetadata) => void;
  setInput: (value: string) => void;
  send: (files?: readonly File[], artifactIds?: readonly string[], replayText?: string) => Promise<boolean>;
}

function displaySessionTitle(title: string) {
  const suffix = " (分支)";
  let number = 0;
  while (title.endsWith(suffix)) {
    number++;
    title = title.slice(0, -suffix.length);
  }
  for (;;) {
    const marker = /^【分支(?:×?([1-9][0-9]*))?】/.exec(title);
    if (!marker) break;
    number += Number(marker[1] ?? 1);
    title = title.slice(marker[0].length);
  }
  return number ? `【分支${number}】${title}` : title;
}

/** 对话工作区：会话列表 + 消息区 + 输入框。 */
export function ChatPanel({
  activeAgent,
  conversations,
  conversation,
  messages,
  input,
  busy,
  pendingText,
  streamText,
  streamReasoning,
  streamTools,
  streamLogs,
  addConversation,
  deleteConversation,
  openConversation,
  forkCurrent,
  changeMode,
  setInput,
  send,
  changeModel,
  changeKnowledgeBases,
  draftModel,
  changeDraftModel,
  draftKnowledgeBaseIds,
  changeDraftKnowledgeBases,
  changeKnowledgeFilters,
  draftKnowledgeFilters,
  changeDraftKnowledgeFilters,
  preparing,
  mode,
  approvalId,
}: ChatPanelProps) {
  const {t} = usePreferences();
  const downloadWord = useWordDownload();
  const agentsLoading = useAgentsLoading();
  const agentsFailed = useWorkspace((state) => state.loadFailed);
  const loadAgents = useWorkspace((state) => state.load);
  const upsertAgent = useWorkspace((state) => state.upsert);
  const handleUiError = useUi((state) => state.handle);
  const setNotice = useUi((state) => state.setNotice);
  const openRunLogs = useUi((state) => state.openRunLogs);
  const messagesLoading = useChat((state) => state.messagesLoading);
  const forking = useChat((state) => state.forking);
  const forkRetryAt = useChat((state) => state.forkRetryAt);
  useEffect(() => {
    if (!forkRetryAt) return;
    const timer = setTimeout(
      () => {
        if (useChat.getState().forkRetryAt === forkRetryAt) useChat.setState({forkRetryAt: 0});
      },
      Math.max(0, forkRetryAt - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [forkRetryAt]);
  const activeRun = useChat((state) => state.activeRun);
  const recoverableRunId = useChat((state) => state.recoverableRunId);
  const runStartedAt = useChat((state) => state.runStartedAt);
  const runProgress = useChat((state) => state.runProgress);
  const stopping = useChat((state) => state.stopping);
  const stop = useChat((state) => state.stop);
  const interruptedReply = useChat((state) => state.interruptedReply);
  const renameConversation = useChat((state) => state.renameConversation);
  const messagesFailed = useChat((state) => state.messagesFailed);
  const [sessionsCollapsed, setSessionsCollapsed] = useState(true);
  const compact = Grid.useBreakpoint().md === false;
  const [workbenchId, setWorkbenchId] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [canvas, setCanvas] = useState<string | null>(null);
  const [canvasWidth, setCanvasWidth] = useState(39);
  const canvasOpen = !!conversation && canvas === conversation.id;
  const [focusMode, focusChat] = useState(false);
  const [reading, readChat] = useState(false);
  useEffect(() => {
    if (!focusMode) return;
    const controller = new AbortController();
    window.addEventListener(
      "keydown",
      (event) => {
        if (event.key === "Escape" && !event.defaultPrevented) focusChat(false);
      },
      {signal: controller.signal},
    );
    return () => controller.abort();
  }, [focusMode]);
  const [toolDrawerConversationId, setToolDrawerConversationId] = useState<string | null>(null);
  const [historyToolResults, setHistoryToolResults] = useState<ToolResultEntry[]>([]);
  const [historyRun, setHistoryRun] = useState<{id: string; conversation: string; reply: string; run: Run}>();
  const [storedPlan, savePlan] = useState<{cid: string; entry: ToolResultEntry}>();
  const scrollPositions = useRef(new Map<string, number>());
  const [titleEdit, setTitleEdit] = useState<{id: string; value: string} | null>(null);
  const [savingTitle, setSavingTitle] = useState(false);
  const [distilling, setDistilling] = useState(false);
  const [directory, setDirectory] = useState<{agentId: string; path: string} | null>(null);
  const [failedRevocations, setFailedRevocations] = useState<ReadonlySet<string>>(new Set());
  const workDirectoryAgentId = useRef(activeAgent?.id ?? null);
  const [choosingWorkDirectory, setChoosingWorkDirectory] = useState(false);
  const [directoryAccess, setDirectoryAccess] = useState<{
    agentId: string;
    access: DirectoryToolAccess;
  } | null>(null);
  const [directoryAccessTick, setDirectoryAccessTick] = useState(0);
  const activeAgentToolSignature = activeAgent?.tool_names?.join("\u0000") ?? "";
  const agentDirectoryAccess =
    activeAgent && directoryAccess && directoryAccess.agentId === activeAgent.id
      ? directoryAccess.access
      : NO_DIRECTORY_TOOL_ACCESS;
  const [selection, setSelection] = useState<{conversationId: string; items: Artifact[]} | null>(null);

  const workDirectory =
    activeAgent && failedRevocations.has(activeAgent.id)
      ? t("工作目录撤销未确认，请点击 × 重试")
      : activeAgent && isTauri() && agentDirectoryAccess.authorized
        ? directory?.agentId === activeAgent.id
          ? directory.path
          : ""
        : "";

  // biome-ignore lint/correctness/useExhaustiveDependencies: 授权变化后重新读取桌面配置
  useEffect(() => {
    const agentId = activeAgent?.id ?? null;
    workDirectoryAgentId.current = agentId;
    setDirectory(null);
    if (!isTauri() || !agentId) return;
    let active = true;
    void import("@tauri-apps/api/core")
      .then(({invoke}) => invoke<string | null>("get_agent_work_directory", {agentId}))
      .then((path) => {
        if (active && path) setDirectory({agentId, path});
      })
      .catch(() => {
        if (active) setDirectory({agentId, path: t("已授权工作目录，路径暂不可用")});
      });
    return () => {
      active = false;
    };
  }, [activeAgent?.id, activeAgent?.local_directory_access, directoryAccessTick]);

  // 输入框里的工作目录只对「当前授权仍然有效、且确实有目录类工具」的 Agent 展示。
  // 能力诊断里的 available_tools 已经过策略判定；桌面端换了文件夹后 grant key
  // 会失效，目录工具落到 denied_tools，这时不能再把旧路径当成可用工作目录显示。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 工具/授权变化后要重新核对目录工具是否仍可用
  useEffect(() => {
    const agentId = activeAgent?.id;
    if (!agentId) return;
    let active = true;
    api
      .agentCapabilityReadiness(agentId)
      .then((report) => {
        if (active) setDirectoryAccess({agentId, access: directoryToolAccess(report)});
      })
      .catch(() => {
        if (active) setDirectoryAccess({agentId, access: NO_DIRECTORY_TOOL_ACCESS});
      });
    return () => {
      active = false;
    };
  }, [activeAgent?.id, activeAgentToolSignature, activeAgent?.local_directory_access, directoryAccessTick]);

  async function chooseWorkDirectory() {
    if (!activeAgent || !isTauri() || choosingWorkDirectory || !agentDirectoryAccess.canAuthorize) return;
    const agentId = activeAgent.id;
    setChoosingWorkDirectory(true);
    try {
      const {invoke} = await import("@tauri-apps/api/core");
      const path = await invoke<string | null>("choose_agent_work_directory", {agentId});
      if (path === null) return;
      const access = activeAgent.local_directory_access === "edit" ? "edit" : "read";
      const saved = await api.updateAgent(activeAgent.id, {
        local_directory_access: access,
        refresh_local_directory_grant: true,
      });
      upsertAgent(saved);
      setFailedRevocations((previous) => {
        const next = new Set(previous);
        next.delete(agentId);
        return next;
      });
      setDirectoryAccessTick((tick) => tick + 1);
      if (workDirectoryAgentId.current !== agentId) return;
      setNotice(t("已为当前 Agent 授权工作目录：{0}", path));
    } catch (error) {
      handleUiError(error);
    } finally {
      setChoosingWorkDirectory(false);
    }
  }
  async function removeWorkDirectory() {
    if (!activeAgent || !isTauri() || choosingWorkDirectory) return;
    const agentId = activeAgent.id;
    setChoosingWorkDirectory(true);
    try {
      const saved = await revokeWorkDirectory(agentId);
      setDirectoryAccess((current) => (current?.agentId === agentId ? null : current));
      setDirectory((current) => (current?.agentId === agentId ? null : current));
      setFailedRevocations((previous) => {
        const next = new Set(previous);
        next.delete(agentId);
        return next;
      });
      upsertAgent(saved);
      if (workDirectoryAgentId.current === agentId) setNotice(t("已移除当前 Agent 的工作目录授权"));
    } catch (error) {
      setFailedRevocations((previous) => new Set(previous).add(agentId));
      handleUiError(error);
    } finally {
      setDirectoryAccessTick((tick) => tick + 1);
      setChoosingWorkDirectory(false);
    }
  }
  const selected = selection?.conversationId === conversation?.id ? (selection?.items ?? []) : [];
  // 必须是稳定引用：它会被传给 `ChatMessages` 里按 `memo` 记忆化的气泡行，
  // 每次渲染新建一个箭头函数会让那层记忆化整体失效（流式时每个 token 都重建）。
  const renderReplyActions = useCallback(
    (id: string, content: string) => {
      const index = messages.findIndex((message) => message.id === id);
      const prompt = messages
        .slice(0, index)
        .reverse()
        .find((message) => message.role === "user");
      return (
        <>
          <ReplyActions
            conversationId={conversation?.id ?? ""}
            id={id}
            content={content}
            prompt={prompt?.content}
            busy={busy || preparing}
          />
          {conversation && (
            <Button size="small" type="text" onClick={() => patchDesk(conversation.id, {correction: id})}>
              {t("纠错")}
            </Button>
          )}
        </>
      );
    },
    [messages, conversation, busy, preparing, t],
  );
  const firstPrompt = (
    messages.find((message) => message.role === "user" && message.content.trim())?.content ?? pendingText
  )
    .trim()
    .replace(/\s+/g, " ");
  const defaultTitle = firstPrompt.length > 60 ? `${firstPrompt.slice(0, 57).trimEnd()}...` : firstPrompt;
  const currentModel = conversation?.model || activeAgent?.model || "";
  const modelName = currentModel.replace(/^local:[^:]+:(?=.)/, "");
  const currentTitle =
    conversation?.title === "New conversation"
      ? defaultTitle || t("新会话")
      : conversation && displaySessionTitle(conversation.title);

  async function saveTitle() {
    if (!titleEdit || titleEdit.id !== conversation?.id || savingTitle || !titleEdit.value.trim()) return;
    setSavingTitle(true);
    try {
      await renameConversation(titleEdit.id, titleEdit.value.trim());
      setTitleEdit(null);
    } catch (error) {
      useUi.getState().handle(error);
    } finally {
      setSavingTitle(false);
    }
  }

  async function distillMemory() {
    if (!conversation || distilling) return;
    setDistilling(true);
    try {
      const created = await api.distillMemories(conversation.id);
      setNotice(created.length ? t("已保存 {0} 条长期记忆", created.length) : t("本次未新增长期记忆。"));
    } catch (error) {
      if (error instanceof ApiError && (error.status === 401 || error.status === 0)) {
        handleUiError(error);
        return;
      }
      const reason = error instanceof Error ? error.message.trim() : "";
      useUi
        .getState()
        .setError(
          reason ? t("记忆提炼失败：{0}", reason) : t("记忆提炼失败，服务未返回具体原因，请稍后重试。"),
        );
    } finally {
      setDistilling(false);
    }
  }
  // biome-ignore lint/correctness/useExhaustiveDependencies: 会话切换时清空选中项，id 就是触发信号
  useEffect(() => {
    setSelection(null);
  }, [conversation?.id]);
  // 工具结果要带完整载荷才能画表格/键值表，摘要串撑不起来，所以直接读 store。
  const streamToolResults = useChat((state) => state.streamToolResults);
  const lastMessage = messages.at(-1);
  const latestReplyContent = streamText || (lastMessage?.role === "assistant" ? lastMessage.content : "");
  const latestAssistantId = lastMessage?.role === "assistant" ? lastMessage.id : "";
  const conversationId = conversation?.id;
  const owner = useAuth((s) => s.me?.key_id);
  useEffect(() => {
    if (!owner || !conversationId) return;
    restoreDesk(owner, conversationId);
    const target = useChat.getState().conversation;
    if (target?.id === conversationId && !messagesLoading && !messagesFailed) {
      void reconnectBackground(target, owner).catch(() => {
        /* Run list may be unavailable to this role. */
      });
    }
  }, [owner, conversationId, messagesLoading, messagesFailed]);
  // 刷新/切换会话后实时流里已经没有工具记录，按最近一次运行把调用明细补回来。
  useEffect(() => {
    setHistoryRun(undefined);
    setHistoryToolResults([]);
    if (!conversationId || busy || messagesLoading || (!latestAssistantId && !interruptedReply?.runId)) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const latestRun = (await api.runs({conversation_id: conversationId, limit: 1})).items[0];
        if (cancelled) return;
        if (latestRun)
          setHistoryRun({
            id: latestRun.id,
            conversation: conversationId,
            reply: latestAssistantId,
            run: latestRun,
          });
        if (!latestRun || latestRun.tool_calls <= 0) {
          if (!cancelled) setHistoryToolResults([]);
          return;
        }
        const page = await api.toolInvocations({run_id: latestRun.id, limit: 200});
        if (cancelled) return;
        setHistoryToolResults(
          [...page.items].reverse().map((item) => ({
            tool: item.tool_name,
            status: item.status,
            completedAt: new Date(item.finished_at ?? item.started_at).getTime(),
            sourceDocumentId:
              (item.tool_name === "word.render" || item.tool_name === "word.preview") &&
              typeof item.arguments?.artifact_id === "string"
                ? item.arguments.artifact_id
                : undefined,
            result: item.result,
            renderer: "",
            errorCode: item.error_code ?? "",
            errorMessage: item.error_message ?? "",
          })),
        );
      } catch {
        if (!cancelled) setHistoryToolResults([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [busy, conversationId, latestAssistantId, messagesLoading, interruptedReply?.runId]);
  // 运行中的实时结果优先；没有实时流时用历史记录兜底。
  const toolResults = streamToolResults.length > 0 ? streamToolResults : historyToolResults;
  const hasPlan = toolResults.some((e) => e.tool === "write_todos" && e.status === "succeeded");
  useEffect(() => {
    if (!conversationId || hasPlan || messagesLoading || messagesFailed) return;
    let current = true;
    const cid = conversationId;
    void request<{todos: unknown[]}>(`/conversations/${encodeURIComponent(cid)}/controls/plan`)
      .then((result) => {
        if (current)
          savePlan(
            result.todos?.length
              ? {
                  cid,
                  entry: {
                    tool: "write_todos",
                    status: "succeeded",
                    completedAt: 0,
                    renderer: "",
                    errorCode: "",
                    errorMessage: "",
                    result,
                  },
                }
              : undefined,
          );
      })
      .catch(() => {
        if (current) savePlan(undefined);
      });
    return () => {
      current = false;
    };
  }, [conversationId, hasPlan, messagesLoading, messagesFailed]);
  const hasToolActivity = streamTools.length > 0 || toolResults.length > 0;
  const slashResults = useChat((state) => state.slashResults);
  const removeSlashResult = useChat((state) => state.removeSlashResult);
  const slashRunning = useChat((state) => state.slashRunning);
  useEffect(() => {
    void loadSlashCatalog();
  }, []);
  const hasHistory = conversations.length > 0;
  const showSessions = hasHistory && !sessionsCollapsed;
  const forkDisabled = forking || forkRetryAt > Date.now();
  const distillDisabled =
    busy || distilling || messages.length < 2 || !messages.some((item) => item.role === "user");
  const newConversationButton = (
    <Button
      type="text"
      size="small"
      icon={<Plus size={17} aria-hidden="true" />}
      title={t("新建会话")}
      aria-label={t("新建会话")}
      onClick={() => void addConversation()}
    />
  );
  const sessionList = showSessions && (
    <section className={compact ? "session-drawer-list" : "sessions"}>
      {!compact && (
        <div className="sessions-head">
          <Heading level={5}>{t("会话")}</Heading>
          {newConversationButton}
          <Button
            type="text"
            size="small"
            icon={<PanelLeftClose size={17} strokeWidth={1.75} />}
            aria-label={t("收起会话列表")}
            title={t("收起会话列表")}
            onClick={() => setSessionsCollapsed(true)}
          />
        </div>
      )}
      <div className="session-list">
        {conversations.map((item) => {
          const title =
            item.id === conversation?.id
              ? currentTitle
              : item.title === "New conversation"
                ? t("新会话")
                : displaySessionTitle(item.title);
          return (
            <div key={item.id} className={`session ${conversation?.id === item.id ? "active" : ""}`}>
              <Tooltip
                openDelay={250}
                title={<span style={{whiteSpace: "normal", overflowWrap: "anywhere"}}>{title}</span>}
              >
                <Button
                  type="button"
                  className="session-open"
                  aria-pressed={conversation?.id === item.id}
                  onClick={() => {
                    openConversation(item);
                    if (compact) setSessionsCollapsed(true);
                  }}
                >
                  <span>{title}</span>
                </Button>
              </Tooltip>
              <Popconfirm
                title={t("删除这个会话？")}
                description={t("会话及其消息将被永久删除。")}
                danger
                onConfirm={() => void deleteConversation(item)}
              >
                <Button
                  type="text"
                  size="small"
                  danger
                  icon={<Trash2 size={14} />}
                  disabled={busy}
                  className="session-delete"
                  aria-label={t("删除会话")}
                  title={busy ? t("运行中无法删除会话") : t("删除会话")}
                />
              </Popconfirm>
            </div>
          );
        })}
      </div>
    </section>
  );
  return (
    <div
      className={`chat-workspace${showSessions && !compact ? " has-history" : ""}${focusMode && conversation ? " chat-focus" : ""}${reading ? " chat-reading" : ""}`}
    >
      {compact ? (
        <Drawer
          placement="left"
          width="min(360px, 100vw)"
          title={t("会话")}
          open={showSessions}
          onClose={() => setSessionsCollapsed(true)}
        >
          {sessionList}
        </Drawer>
      ) : (
        sessionList
      )}
      {hasHistory && (compact || sessionsCollapsed) && (
        <Button
          type="button"
          className={`sessions-expand${compact ? " sessions-expand-compact" : ""}`}
          icon={compact ? <History size={18} /> : <PanelLeftOpen size={18} strokeWidth={1.75} />}
          aria-label={t("展开会话列表")}
          aria-expanded={showSessions}
          aria-haspopup={compact ? "dialog" : undefined}
          title={t("展开会话列表")}
          onClick={() => setSessionsCollapsed(false)}
        >
          {compact ? <span>{t("会话")}</span> : undefined}
        </Button>
      )}
      <section className="chat">
        {!activeAgent && agentsLoading ? (
          <div className="welcome">
            <Spin size="large" />
          </div>
        ) : !activeAgent && agentsFailed ? (
          <div className="welcome">
            <p>{t("Agent 加载失败")}</p>
            <Button onClick={() => void loadAgents()}>{t("重试")}</Button>
          </div>
        ) : !conversation ? (
          <div className="welcome">
            <div className="chat-welcome-hero">
              <span className="chat-start-icon" aria-hidden="true">
                <Bot size={24} strokeWidth={1.75} />
              </span>
              <h2>{activeAgent?.name ?? t("还没有 Agent")}</h2>
              {activeAgent && (
                <p className="chat-welcome-message">
                  {activeAgent.welcome_message?.trim() ||
                    activeAgent.description?.trim() ||
                    t("说说你想解决的问题，或选一个话题开始。")}
                </p>
              )}
              {activeAgent && (
                <div className="chat-welcome-actions">
                  <AgentOverview agent={activeAgent} />
                  <ToolPreflight agentId={activeAgent.id} mode={mode} />
                </div>
              )}
              {activeAgent && <WelcomeStarters agent={activeAgent} input={input} setInput={setInput} />}
            </div>
            {activeAgent && (
              <SmartTask
                active={activeAgent.id}
                currentModel={draftModel || activeAgent.model}
                input={input}
                mode={mode}
                disabled={busy || preparing}
                changeMode={changeMode}
                changeModel={changeDraftModel}
                messages={[]}
              />
            )}
            {activeAgent ? (
              <ChatComposer
                key={activeAgent.id}
                input={input}
                busy={busy || preparing}
                workDirectory={workDirectory}
                choosingWorkDirectory={choosingWorkDirectory}
                onChooseWorkDirectory={
                  isTauri() && agentDirectoryAccess.canAuthorize
                    ? () => void chooseWorkDirectory()
                    : undefined
                }
                onRemoveWorkDirectory={removeWorkDirectory}
                setInput={setInput}
                mode={mode}
                changeMode={changeMode}
                assist={
                  <TextAssist
                    key={activeAgent.id}
                    agentId={activeAgent.id}
                    kind="draft"
                    source={input}
                    disabled={busy || preparing}
                    onApply={setInput}
                    variant="text"
                    className="composer-assist"
                    icon={<Sparkles size={14} aria-hidden="true" />}
                  />
                }
                // 还没有会话：这里的模型/知识库先留在草稿里，建会话时一起提交
                model={draftModel}
                agentModel={activeAgent.model}
                changeModel={changeDraftModel}
                knowledgeBaseIds={draftKnowledgeBaseIds}
                changeKnowledgeBases={changeDraftKnowledgeBases}
                knowledgeFilters={draftKnowledgeFilters}
                changeKnowledgeFilters={changeDraftKnowledgeFilters}
                supportsImages={activeAgent.supports_image_input === true}
                send={send}
                addConversation={addConversation}
              />
            ) : (
              <Link className="primary chat-start-link" to="/agents">
                {t("Agent 管理")}
              </Link>
            )}
          </div>
        ) : (
          <>
            <div className="chat-head">
              <div className="chat-title">
                <Tooltip title={currentTitle}>
                  <b>{currentTitle}</b>
                </Tooltip>
                <Button
                  type="text"
                  size="small"
                  icon={<Pencil size={14} aria-hidden="true" />}
                  aria-label={t("编辑会话标题")}
                  title={t("编辑会话标题")}
                  onClick={() => setTitleEdit({id: conversation.id, value: currentTitle ?? ""})}
                />
                <small title={[activeAgent?.name, currentModel].filter(Boolean).join(" · ")}>
                  {[modelName, activeAgent?.name].filter(Boolean).join(" · ")}
                </small>
              </div>
              {(!showSessions || compact || focusMode) && newConversationButton}
              <ChatToolbar
                key={owner}
                owner={owner}
                agent={conversation.agent_id ?? activeAgent?.id ?? ""}
                onCanvasWidth={setCanvasWidth}
              >
                <Button
                  size="small"
                  aria-pressed={focusMode}
                  icon={<Focus size={16} />}
                  onClick={() => focusChat(!focusMode)}
                >
                  {focusMode ? t("退出专注") : t("专注")}
                </Button>
                <Button
                  size="small"
                  icon={<BookOpen size={16} />}
                  aria-pressed={reading}
                  onClick={() => readChat(!reading)}
                >
                  {reading ? t("退出阅读") : t("阅读")}
                </Button>
                <Button
                  size="small"
                  aria-pressed={canvasOpen}
                  icon={<PanelsTopLeft size={16} />}
                  onClick={() => setCanvas(canvasOpen ? null : conversation.id)}
                >
                  {t("画布")}
                </Button>
                <ChatTools
                  key={`tools-${conversation.id}`}
                  conversation={conversation}
                  tools={toolResults}
                  send={(text) => send(undefined, undefined, text)}
                />
                <ConversationActivity
                  key={`activity-${conversation.id}`}
                  id={conversation.id}
                  tools={toolResults}
                  disabled={preparing || messagesLoading || messagesFailed}
                />
                {activeAgent && <AgentOverview agent={activeAgent} />}
                {activeAgent && (
                  <ToolPreflight agentId={activeAgent.id} mode={mode} conversationId={conversation.id} />
                )}
                {activeAgent && (
                  <TextAssist
                    key={`title-${conversation.id}`}
                    agentId={activeAgent.id}
                    conversationId={conversation.id}
                    kind="title"
                    source={currentTitle ?? conversation.title}
                    disabled={busy || preparing || !messages.some((message) => message.role === "user")}
                    onApply={(title) => renameConversation(conversation.id, title)}
                    icon={<WandSparkles size={14} aria-hidden="true" />}
                  />
                )}
                <ChatArtifacts
                  key={`artifacts-${conversation.id}`}
                  open={workbenchId === conversation.id}
                  onOpenChange={(open) => setWorkbenchId(open ? conversation.id : null)}
                  agentId={conversation.agent_id ?? activeAgent?.id ?? ""}
                  conversationId={conversation.id}
                  busy={busy || preparing || selected.length >= 5}
                  onReference={(artifact) => {
                    if (!selected.some((item) => item.id === artifact.id))
                      setSelection({conversationId: conversation.id, items: [...selected, artifact]});
                  }}
                />
                <Button
                  size="small"
                  icon={<History size={15} />}
                  onClick={() => setHistoryOpen(true)}
                  title={t("查看会话历史版本")}
                >
                  {t("历史")}
                </Button>
                <Button
                  size="small"
                  icon={<GitFork size={14} aria-hidden="true" />}
                  loading={forking}
                  disabled={forkDisabled}
                  onClick={forkCurrent}
                  title={
                    forking
                      ? t("正在创建分支")
                      : forkRetryAt > Date.now()
                        ? t("请求限流，请稍后重试")
                        : t("复制整个会话到新分支")
                  }
                >
                  {t("分叉")}
                </Button>
                <Button
                  size="small"
                  icon={<Sparkles size={15} />}
                  loading={distilling}
                  disabled={distillDisabled}
                  onClick={() => void distillMemory()}
                  title={
                    messages.length < 2 ? t("至少需要两条消息才能提炼记忆") : t("把这段会话提炼成长期记忆")
                  }
                >
                  {t("提炼记忆")}
                </Button>
              </ChatToolbar>
            </div>
            <Modal
              open={titleEdit?.id === conversation.id}
              title={t("编辑会话标题")}
              confirmLoading={savingTitle}
              onCancel={() => {
                if (!savingTitle) setTitleEdit(null);
              }}
              onOk={() => void saveTitle()}
              okText={t("保存")}
              cancelText={t("取消")}
            >
              <Input
                aria-label={t("编辑会话标题")}
                value={titleEdit?.value ?? ""}
                maxLength={200}
                disabled={savingTitle}
                onChange={(event) => setTitleEdit({id: conversation.id, value: event.target.value})}
                onPressEnter={() => void saveTitle()}
              />
            </Modal>
            <ChatShelf chat={conversation} />
            <ChatMessages
              conversationId={conversation.id}
              messagesLoading={messagesLoading}
              savedScrollTop={
                scrollPositions.current.get(conversation.id) ?? readPosition(owner, conversation.id)
              }
              onScrollTopChange={(top) => {
                scrollPositions.current.set(conversation.id, top);
                storePosition(owner, conversation.id, top);
              }}
              messages={messages}
              agent={activeAgent}
              busy={busy}
              pendingText={
                messages.some((message) => message.id === activeRun?.userMessageId) ? "" : pendingText
              }
              runStartedAt={runStartedAt}
              runProgress={runProgress}
              streamText={streamText}
              streamReasoning={streamReasoning}
              streamTools={streamTools}
              runId={activeRun?.id}
              results={
                busy
                  ? streamToolResults
                  : interruptedReply?.conversationId === conversation.id
                    ? undefined
                    : historyRun?.conversation === conversation.id &&
                        historyRun.reply === latestAssistantId &&
                        historyToolResults.length
                      ? historyToolResults
                      : streamToolResults
              }
              streamLogs={streamLogs}
              renderActions={renderReplyActions}
              latestReplyTools={
                (hasToolActivity || latestReplyContent.trim()) && (
                  <>
                    <div className="chat-reply-tools">
                      {hasToolActivity && (
                        <UnstyledButton
                          type="button"
                          className="chat-tool-toggle"
                          aria-label={t("工具调用")}
                          aria-haspopup="dialog"
                          title={t("工具调用")}
                          onClick={() => setToolDrawerConversationId(conversation.id)}
                        >
                          <Wrench size={15} aria-hidden="true" />
                          <span>{t("工具调用")}</span>
                        </UnstyledButton>
                      )}
                      <ReplyFullscreenButton content={latestReplyContent} />
                    </div>
                    {hasToolActivity && (
                      <Drawer
                        title={t("工具调用")}
                        placement="right"
                        className="tool-call-drawer"
                        open={toolDrawerConversationId === conversation.id}
                        onClose={() => setToolDrawerConversationId(null)}
                      >
                        {!busy &&
                          historyRun?.conversation === conversation.id &&
                          historyRun.reply === latestAssistantId && (
                            <TurnMetrics key={historyRun.id} runId={historyRun.id} turn={1} />
                          )}
                        <Collapse
                          className="tool-call-collapse"
                          items={[...toolResults].reverse().map((entry, index) => ({
                            key: `${entry.completedAt}-${index}`,
                            label: (
                              <span className="tool-call-summary">
                                <span className="tool-call-main">
                                  <strong>{entry.tool}</strong>
                                  <Tag
                                    color={
                                      entry.status === "succeeded"
                                        ? "success"
                                        : ["failed", "error", "denied"].includes(entry.status)
                                          ? "error"
                                          : "default"
                                    }
                                  >
                                    {entry.status}
                                  </Tag>
                                </span>
                                <time dateTime={new Date(entry.completedAt).toISOString()}>
                                  {new Date(entry.completedAt).toLocaleTimeString([], {
                                    hour: "2-digit",
                                    minute: "2-digit",
                                    second: "2-digit",
                                  })}
                                </time>
                              </span>
                            ),
                            children: (
                              <ToolResultView
                                tool={entry.tool}
                                status={entry.status}
                                result={entry.result}
                                renderer={entry.renderer}
                                errorCode={entry.errorCode}
                                errorMessage={entry.errorMessage}
                              />
                            ),
                          }))}
                        />
                        {busy && runProgress?.tool && !runProgress.status && (
                          <p>
                            {runProgress.tool} <Tag color="processing">{t("正在运行")}</Tag>
                          </p>
                        )}
                      </Drawer>
                    )}
                  </>
                )
              }
            >
              {!busy && !messagesLoading && (
                <RunHistory
                  key={conversation.id}
                  conversationId={conversation.id}
                  latest={
                    historyRun?.conversation === conversation.id && historyRun.reply === latestAssistantId
                      ? historyRun.run
                      : undefined
                  }
                />
              )}
              {slashResults.map((card) => (
                <SlashResultCard key={card.id} card={card} onRemove={removeSlashResult} />
              ))}
              {slashRunning && (
                <div className="slash-running" role="status">
                  {t("正在执行")} {slashRunning}…
                </div>
              )}
              {messagesLoading && (
                <div className="ui-card-loading">
                  <Spin />
                </div>
              )}
              {messagesFailed && (
                <div className="ui-card-loading">
                  <Button onClick={() => openConversation(conversation)}>{t("重试")}</Button>
                </div>
              )}
              {interruptedReply && interruptedReply.conversationId === conversation.id && (
                <div className="chat-approval-note chat-interruption" role="status">
                  <div className="chat-interruption-copy">
                    <RunNotice message={interruptedReply.message} />
                    <RunFiles
                      results={
                        historyRun?.conversation === conversation.id &&
                        historyRun.id === interruptedReply.runId
                          ? [...historyToolResults, ...streamToolResults]
                          : streamToolResults
                      }
                    />
                    {interruptedReply.timeoutRunId && (
                      <TurnMetrics
                        key={interruptedReply.timeoutRunId}
                        runId={interruptedReply.timeoutRunId}
                        turn={interruptedReply.progress?.turn ?? 1}
                      />
                    )}
                    {interruptedReply.prompt &&
                      !messages.some((item) => item.id === interruptedReply.draftId) && (
                        <div className="chat-interruption-prompt">{interruptedReply.prompt}</div>
                      )}
                    {interruptedReply.progress && (
                      <div className="chat-interruption-message">
                        {[
                          interruptedReply.progress.turn > 0 &&
                            t("第 {0} 轮", interruptedReply.progress.turn),
                          interruptedReply.progress.tool,
                          interruptedReply.progress.status,
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </div>
                    )}
                    {interruptedReply.reasoning?.trim() && (
                      <ReasoningBlock text={interruptedReply.reasoning} />
                    )}
                    {!!interruptedReply.logs?.length && <StreamLogBlock logs={interruptedReply.logs} />}
                    {interruptedReply.partial &&
                      !messages.some((item) => item.id === interruptedReply.draftId) && (
                        <div className="chat-interruption-partial">{interruptedReply.partial}</div>
                      )}
                    {interruptedReply.logLookup && (
                      <Button
                        type="link"
                        className="run-log-trigger"
                        onClick={() => interruptedReply.logLookup && openRunLogs(interruptedReply.logLookup)}
                      >
                        {t("查看运行日志")}
                      </Button>
                    )}
                  </div>
                  <div className="chat-interruption-actions">
                    {interruptedReply.retry && (
                      <Button disabled={busy || preparing} onClick={interruptedReply.retry}>
                        {interruptedReply.actionLabel ?? t("重试")}
                      </Button>
                    )}
                    <ResumeWork
                      key={conversation.id}
                      id={conversation.id}
                      disabled={busy || preparing}
                      send={(text) => send(undefined, undefined, text)}
                    />
                  </div>
                </div>
              )}
              {!messages.length &&
                !busy &&
                !messagesLoading &&
                !messagesFailed &&
                interruptedReply?.conversationId !== conversation.id && (
                  <div className="chat-message-empty">
                    <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("输入第一条任务开始对话。")} />
                  </div>
                )}
            </ChatMessages>
            {!busy && <PromptPreflight conversation={conversation} input={input} />}
            {!busy && (
              <SmartTask
                key={`routing-${conversation.id}`}
                conversation={conversation}
                active={conversation.agent_id}
                currentModel={currentModel}
                input={input}
                mode={mode}
                disabled={preparing || messagesLoading || messagesFailed}
                changeMode={changeMode}
                changeModel={changeModel}
                messages={messages}
              />
            )}
            {!busy && recoverableRunId && (
              <div className="run-watch">
                <small role="status">{t("任务已中断，可从已保存的步骤继续。")}</small>
                <Button
                  size="small"
                  disabled={preparing || messagesLoading}
                  onClick={() => void resumeCheckpoint(conversation, recoverableRunId)}
                >
                  {t("断点续跑")}
                </Button>
              </div>
            )}
            {activeRun && <RunWatch key={`watch-${activeRun.id}`} runId={activeRun.id} />}
            <ConversationApprovals
              key={`approvals-${conversation.id}`}
              conversationId={conversation.id}
              approvalId={approvalId}
            />
            <ConversationHistory
              conversationId={conversation.id}
              open={historyOpen}
              sending={busy || preparing}
              resume={(text) => send(undefined, undefined, text)}
              onOpenChange={setHistoryOpen}
              onRestored={openConversation}
              onError={(error) => useUi.getState().handle(error)}
            />
            <ChatComposer
              key={`composer-${conversation.id}`}
              runBar={
                <>
                  <QuickTools
                    createConversation={addConversation}
                    fork={forkDisabled ? undefined : forkCurrent}
                    distill={distillDisabled ? undefined : distillMemory}
                    workbench={() => setWorkbenchId(conversation.id)}
                    details={hasToolActivity ? () => setToolDrawerConversationId(conversation.id) : undefined}
                    history={() => setHistoryOpen(true)}
                    canvas={canvasOpen}
                    toggleCanvas={() => setCanvas(canvasOpen ? null : conversation.id)}
                    reading={reading}
                    toggleReading={() => readChat(!reading)}
                    focused={focusMode}
                    toggleFocus={() => focusChat(!focusMode)}
                  />
                  <RunControls
                    id={conversation.id}
                    tools={
                      !hasPlan && storedPlan?.cid === conversation.id
                        ? [...toolResults, storedPlan.entry]
                        : toolResults
                    }
                    pause={
                      <>
                        {hasToolActivity && (
                          <Button size="small" onClick={() => setToolDrawerConversationId(conversation.id)}>
                            {t("执行详情")}
                          </Button>
                        )}
                        {activeRun && (
                          <PauseControl
                            key={`pause-${activeRun.id}`}
                            id={conversation.id}
                            runId={activeRun.id}
                          />
                        )}
                      </>
                    }
                  />
                </>
              }
              onStop={activeRun?.conversationId === conversation.id ? stop : undefined}
              stopping={stopping}
              workDirectory={workDirectory}
              choosingWorkDirectory={choosingWorkDirectory}
              onChooseWorkDirectory={
                isTauri() && agentDirectoryAccess.canAuthorize ? () => void chooseWorkDirectory() : undefined
              }
              onRemoveWorkDirectory={removeWorkDirectory}
              input={input}
              busy={busy || preparing}
              setInput={setInput}
              mode={mode}
              changeMode={changeMode}
              assist={
                activeAgent ? (
                  <TextAssist
                    key={`draft-${conversation.id}`}
                    agentId={activeAgent.id}
                    conversationId={conversation.id}
                    kind="draft"
                    source={input}
                    disabled={busy || preparing}
                    onApply={setInput}
                    variant="text"
                    className="composer-assist"
                    icon={<Sparkles size={14} aria-hidden="true" />}
                  />
                ) : null
              }
              model={conversation.model ?? ""}
              agentModel={activeAgent?.model ?? ""}
              changeModel={changeModel}
              knowledgeBaseIds={conversation.knowledge_base_ids ?? []}
              changeKnowledgeBases={changeKnowledgeBases}
              knowledgeFilters={conversation.knowledge_filters}
              changeKnowledgeFilters={changeKnowledgeFilters}
              supportsImages={activeAgent?.supports_image_input === true}
              artifacts={selected}
              removeArtifact={(id) =>
                setSelection({
                  conversationId: conversation.id,
                  items: selected.filter((item) => item.id !== id),
                })
              }
              send={async (files) => {
                const wordCommand = /^\s*(?:生成|导出)\s*word(?:\s*(?:格式|文档|文件))?[。！!]?\s*$/i;
                if (!files?.length && !selected.length && wordCommand.test(input)) {
                  const reply = [...messages]
                    .reverse()
                    .find((message) => message.role === "assistant" && message.content.trim());
                  if (!reply) {
                    useUi.getState().setError(t("当前会话没有可导出的回复"));
                    return false;
                  }
                  try {
                    if (!(await downloadWord(conversation.id, reply.id))) return false;
                    if (
                      useChat.getState().conversation?.id === conversation.id &&
                      useChat.getState().input === input
                    ) {
                      setInput("");
                    }
                    return true;
                  } catch (error) {
                    useUi.getState().setError(error instanceof Error ? error.message : t("操作失败"));
                    return false;
                  }
                }
                const sent = await send(files, selected.length ? selected.map((item) => item.id) : undefined);
                if (sent)
                  setSelection((current) => (current?.conversationId === conversation.id ? null : current));
                return sent;
              }}
              addConversation={addConversation}
            />
          </>
        )}
      </section>
      {conversation && (
        <Drawer
          title={t("对话画布")}
          open={canvasOpen}
          placement="right"
          width={`min(100vw, max(560px, ${canvasWidth}vw))`}
          className="chat-canvas-drawer"
          styles={{body: {padding: 0}}}
          destroyOnHidden={!!owner}
          onClose={() => setCanvas(null)}
        >
          <div className="canvas-slot">
            {owner ? (
              canvasOpen && (
                <CanvasFiles
                  key={JSON.stringify([owner, conversation.id])}
                  id={conversation.id}
                  storageKey={canvasKey(owner, conversation.id)}
                  agent={conversation.agent_id}
                  messages={messages}
                />
              )
            ) : (
              <ChatCanvas
                key={JSON.stringify([owner, conversation.id])}
                agent={conversation.agent_id}
                messages={messages}
              />
            )}
          </div>
        </Drawer>
      )}
    </div>
  );
}
