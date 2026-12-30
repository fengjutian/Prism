import {UnstyledButton} from "@prism/ui";
import {ArrowDown, CheckCircle2, Clock3} from "lucide-react";
import {
  ChatAvatar as Avatar,
  ChatMessage as CsMessage,
  ChatTypingIndicator as TypingIndicator,
} from "@prism/ui";
import {memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState} from "react";
import type {ReactNode} from "react";
import {Link} from "react-router-dom";
import {Button, Collapsible, CollapsibleContent, CollapsibleTrigger} from "@prism/ui";
import {downloadMessageAttachment} from "../../../api";
import {useVisibleInterval} from "../../../shared/useVisibleInterval";
import {usePreferences} from "../../../preferences/Preferences";
import {decodeStreamLog} from "../../../stores/chat";
import {AgentAvatar} from "@shared/app/AgentAvatar";
import {UserAvatar} from "@shared/app/UserAvatar";
import {Tooltip} from "@prism/ui";
import type {Agent, Message, MessageCitation} from "../../../types";
import {VerificationSummary} from "./VerificationSummary";
import {patchDesk, useTasks} from "../tasks/taskState";
import {ConversationFind} from "./ConversationFind";
import {VirtualRow, nearestRow} from "./VirtualRow";
import {MessageMark} from "../conversation/ChatShelf";
import {Markdown} from "./markdown";
import {ReplySources} from "./ReplySources";
import {RunFiles, TurnMetrics} from "./RunEvidence";
import {linkDeliveredFiles} from "./linkDeliveredFiles";
// 组件库基础样式必须在覆盖样式之前加载：这里自己引入一次，
// 不依赖 ChatComposer 那边先被加载，顺序才是确定的。
import "@chatscope/chat-ui-kit-styles/dist/default/styles.min.css";
import "./markdown.css";
import "./chat-messages.css";

/** 气泡在同一方连续出现时的位置：决定圆角与头像留白。 */
type BubblePosition = "single" | "first" | "normal" | "last";

export interface ChatMessagesProps {
  conversationId: string;
  messagesLoading?: boolean;
  savedScrollTop?: number;
  onScrollTopChange?: (top: number) => void;
  messages: readonly Message[];
  agent: Agent | null;
  busy: boolean;
  pendingText: string;
  runStartedAt?: number | null;
  runProgress?: import("../../../client/runProgress").RunProgress | null;
  streamText: string;
  /** 运行中模型的思考增量；有内容时在实时气泡里单独显示。 */
  streamReasoning?: string;
  /** Tool lifecycle events received during the current run, in arrival order. */
  streamTools?: readonly string[];
  runId?: string;
  results?: readonly import("../../../types").ToolResultEntry[];
  streamLogs: readonly string[];
  renderActions?: (id: string, content: string) => ReactNode;
  latestReplyTools?: ReactNode;
  /** 消息区尾部的内容：命令结果卡片、工具结果、空态等。 */
  children?: ReactNode;
}

function ThinkingIndicator({
  startedAt,
  progress,
}: {
  startedAt: number;
  progress: ChatMessagesProps["runProgress"];
}) {
  const {t} = usePreferences();
  const [now, setNow] = useState(Date.now);
  useVisibleInterval(() => setNow(Date.now()), 1000);
  const seconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  const elapsed = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  let activity = t("正在思考…");
  const retry = progress?.retry;
  const remaining = retry ? Math.ceil((retry.until - Math.max(now, Date.now())) / 1000) : 0;
  if (retry && !progress?.output && (retry.kind === "timeout" || retry.kind === "connection")) {
    activity = retry.kind === "timeout" ? t("模型响应超时，正在重试") : t("模型连接中断，正在重试");
  } else if (retry && remaining > 0 && !progress?.output) {
    activity =
      retry.kind === "busy"
        ? t("模型服务繁忙，{0} 秒后自动重试", remaining)
        : t("模型请求受限，{0} 秒后自动重试", remaining);
  } else if (progress?.tool) {
    const status =
      progress.status === "succeeded"
        ? t("成功")
        : progress.status === "denied"
          ? t("已拒绝")
          : /^(failed|error|timed_out|blocked)$/.test(progress.status ?? "")
            ? t("失败")
            : progress.status;
    activity = progress.status
      ? t("工具 {0} 已返回 · {1}", progress.tool, status ?? "")
      : t("正在调用工具 {0}", progress.tool);
  } else if (progress?.output) {
    activity = progress.output === "answer" ? t("正在生成回答") : t("正在思考…");
  } else if (progress?.turn) {
    activity =
      now - (progress.turnStartedAt ?? startedAt) >= 30_000
        ? t("第 {0} 轮 · 模型响应较慢，请稍候", progress.turn)
        : t("第 {0} 轮 · 等待模型响应", progress.turn);
  }
  const info = progress?.capabilities;
  const reason =
    info?.reason === "denied"
      ? t("工具调用被拒绝")
      : info?.reason === "probe_limit"
        ? t("已达到探测上限")
        : t("未找到所需工具");
  return (
    <div className="run-steps">
      <div className="run-steps-head">
        <strong>{t("运行过程")}</strong>
        <span>
          <Clock3 size={13} aria-hidden />
          {info ? t("已运行 {0}", elapsed) : t("已等待 {0}", elapsed)}
        </span>
      </div>
      <ol>
        <li>
          <CheckCircle2 size={15} aria-hidden />
          {t("已发送任务请求")}
        </li>
        {info && (
          <li>
            <CheckCircle2 size={15} aria-hidden />
            {info.calls || info.probes
              ? t(
                  "本轮提供 {0} 个工具 · 此前调用 {1} 次 · 其中探测 {2} 次",
                  info.offered,
                  info.calls,
                  info.probes,
                )
              : t("本轮可用工具 {0} 个，尚未调用", info.offered)}
          </li>
        )}
        {info && info.phase !== "execute" && (
          <li>
            <CheckCircle2 size={15} aria-hidden />
            {reason}
          </li>
        )}
        <li className="run-step-current" role="status">
          <span aria-hidden />
          <div>
            {info && info.phase !== "execute" && (
              <div>{info.phase === "replan" ? t("正在重新规划") : t("正在整理可交付内容")}</div>
            )}
            {activity}
          </div>
        </li>
      </ol>
    </div>
  );
}

/** 一条待渲染的气泡：历史消息与运行中的临时气泡统一成同一种形状。 */
interface Bubble {
  verification?: Message["verification"];
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAt?: string;
  citations?: MessageCitation[];
  attachments?: Message["attachments"];
  /** 运行中的临时气泡：还没落库。 */
  live?: boolean;
  /** 运行中模型的思考增量（仅实时气泡有）。 */
  reasoning?: string;
}

/**
 * 按同一方连续出现的情况算出每条气泡的位置。
 * 连续两条同角色时：第一条 first、中间 normal、最后一条 last，只有一条时 single。
 */
export function bubblePositions(bubbles: readonly Bubble[]): BubblePosition[] {
  return bubbles.map((bubble, index) => {
    const previous = bubbles[index - 1];
    const next = bubbles[index + 1];
    const sameBefore = previous?.role === bubble.role;
    const sameAfter = next?.role === bubble.role;
    if (!sameBefore && !sameAfter) return "single";
    if (!sameBefore) return "first";
    if (!sameAfter) return "last";
    return "normal";
  });
}

/** 思考过程：模型实时推理内容，与正文分开展示。 */
export function ReasoningBlock({text, streaming = false}: {text: string; streaming?: boolean}) {
  const {t} = usePreferences();
  const body = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const [open, setOpen] = useState(streaming);
  useLayoutEffect(() => {
    const el = body.current;
    if (text && open && streaming && follow.current && el) el.scrollTop = el.scrollHeight;
  }, [text, streaming, open]);

  return (
    <Collapsible className="reasoning-block" open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger>
        {t("思考过程")}
        {streaming && <span className="reasoning-pulse" aria-hidden="true" />}
      </CollapsibleTrigger>
      <CollapsibleContent keepMounted>
        <div
          className="reasoning-body"
          ref={body}
          onScroll={({currentTarget: el}) => {
            follow.current = el.scrollHeight - el.clientHeight - el.scrollTop <= 4;
          }}
        >
          <Markdown content={text} />
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}

/** 执行日志：折叠块里按 stdout / stderr 分色显示容器实时输出。 */
export function StreamLogBlock({logs}: {logs: readonly string[]}) {
  const {t} = usePreferences();
  const stages: Record<string, string> = {
    plan: t("准备制作"),
    build: t("生成页面"),
    resume: t("复用已完成页面"),
    fallback: t("调整页面布局"),
    failed: t("该页待修正"),
    review: t("渲染检查"),
    repair: t("修复页面"),
    ready: t("验收通过"),
    draft: t("草稿待复核"),
  };
  const entries = logs.map(decodeStreamLog);
  const lines = entries.flatMap(({tool, text, stream}) => {
    if (tool !== "ppt.create_deck" || !text.startsWith("progress:")) return [{tool, text, stream}];
    return Array.from(text.matchAll(/progress:([a-z]+):(\d+):(\d+)/g), ([, stage, page, total]) => ({
      tool,
      stream,
      text: t("PPT · {0} · {1}/{2} 页", stages[stage] ?? stage, page, total),
    }));
  });
  const latest = lines[lines.length - 1];
  return (
    <Collapsible className="stream-log" defaultOpen={logs.length <= 2}>
      <CollapsibleTrigger>
        {latest?.tool === "ppt.create_deck" && entries[entries.length - 1]?.text.startsWith("progress:")
          ? latest.text
          : t("执行日志")}
      </CollapsibleTrigger>
      <CollapsibleContent className="stream-log-body">
        {lines.map(({stream, tool, text}, index) => {
          return (
            <div key={index} className={`stream-log-entry ${stream === "stderr" ? "stderr" : "stdout"}`}>
              {tool && <span className="stream-log-tool">{tool}</span>}
              <div className="stream-log-text">{text}</div>
            </div>
          );
        })}
      </CollapsibleContent>
    </Collapsible>
  );
}

function RunActivity({
  tools,
  logs,
  results = [],
}: {
  tools: readonly string[];
  logs: readonly string[];
  results?: ChatMessagesProps["results"];
}) {
  const {t} = usePreferences();
  const latestByTool = new Map<string, string>();
  const groups = new Map<string, number>();
  for (const entry of tools) {
    const separator = entry.lastIndexOf(":");
    const tool = separator > 0 ? entry.slice(0, separator) : entry;
    const status = separator > 0 ? entry.slice(separator + 1) : t("正在运行");
    latestByTool.delete(tool);
    const group = tool.split(".")[0];
    groups.set(group, (groups.get(group) ?? 0) + 1);
    latestByTool.set(tool, status);
  }
  const recent = [...latestByTool].slice(-8).map(([tool, status]) => ({tool, status}));
  const latestResults = new Map(results.map((result) => [result.tool, result]));
  if (!recent.length && !logs.length) return null;
  return (
    <section className="run-activity" aria-label={t("运行过程")}>
      <Collapsible defaultOpen>
        <CollapsibleTrigger>
          <strong className="run-activity-title">
            {t("工具与日志")} · {t("{0} 条动态", tools.length)} · {t("{0} 条日志", logs.length)}
          </strong>
        </CollapsibleTrigger>
        <CollapsibleContent keepMounted>
          {recent.length > 0 && (
            <ol className="run-activity-tools">
              <li>{Array.from(groups, ([key, count]) => key + " × " + count).join(" · ")}</li>
              {recent.map((entry) => {
                const failure = /^(failed|error|denied|timed_out|blocked)$/.test(entry.status);
                const detail = latestResults.get(entry.tool);
                const move =
                  entry.tool === "local_directory.move" &&
                  entry.status === "succeeded" &&
                  detail?.status === "succeeded" &&
                  typeof detail.result === "object" &&
                  detail.result !== null
                    ? (detail.result as Record<string, unknown>)
                    : null;
                return (
                  <li key={entry.tool}>
                    <span style={{overflowWrap: "anywhere"}}>
                      {entry.tool}
                      {move && typeof move.path === "string" && typeof move.destination === "string" && (
                        <>
                          <br />
                          {move.path} → {move.destination}
                          {typeof move.purpose === "string" && (
                            <>
                              <br />
                              {t("Agent 说明的用途")} · {move.purpose}
                            </>
                          )}
                        </>
                      )}
                    </span>
                    <div className={`run-activity-status status-${entry.status}`}>
                      {failure ? (
                        <Collapsible>
                          <CollapsibleTrigger>
                            {detail?.errorCode === "tool_not_bound"
                              ? t("工具未绑定")
                              : detail?.errorCode === "tool_not_offered"
                                ? t("本轮未提供")
                                : detail?.errorCode === "dependency_missing"
                                  ? t("缺少运行依赖")
                                  : detail?.errorCode === "tool_disabled"
                                    ? t("工具已停用")
                                    : detail?.errorCode === "tool_timeout"
                                      ? t("工具执行超时")
                                      : detail?.errorCode === "tool_arguments_invalid"
                                        ? t("参数错误")
                                        : detail?.errorCode === "tool_not_found"
                                          ? t("工具不存在")
                                          : detail?.errorCode === "tool_execution_failed"
                                            ? t("执行失败")
                                            : detail?.errorCode === "policy_denied"
                                              ? t("权限不足")
                                              : entry.status === "denied"
                                                ? t("已拒绝")
                                                : detail?.errorCode === "binary_read" ||
                                                    detail?.errorCode === "repeated_failure"
                                                  ? t("已跳过")
                                                  : t("失败")}
                          </CollapsibleTrigger>
                          <CollapsibleContent keepMounted>
                            {detail?.errorMessage ||
                              detail?.errorCode ||
                              t("未返回详细原因，请查看运行日志。")}
                          </CollapsibleContent>
                        </Collapsible>
                      ) : entry.status === "succeeded" ? (
                        t("成功")
                      ) : (
                        entry.status
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
          {logs.length > 0 && <StreamLogBlock logs={logs} />}
        </CollapsibleContent>
      </Collapsible>
    </section>
  );
}

/** 只显示时分，日期在会话列表里已经有了。 */
function clockTime(iso: string, locale: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString(locale, {hour: "2-digit", minute: "2-digit"});
}

const NO_BUBBLES: Bubble[] = [];
const NO_LOGS: readonly string[] = [];

/**
 * 单条气泡。
 *
 * 单独抽成 `memo` 组件是为了流式输出：父级每收到一个 token 都会重渲染，
 * 但历史气泡的 `bubble` 引用与 `position` 值都不变，于是整行直接跳过——
 * 既不重复解析 Markdown，也不重建 ChatScope 的 DOM 结构。
 * 只有正在流式的那一条（`live`）会真正重渲染。
 *
 * 导出是为了让 `ChatMessages.memo.test.tsx` 能锁住这层记忆化，避免被无意改回普通组件。
 */
export const BubbleRow = memo(function BubbleRow({
  bubble,
  position,
  agent,
  anchorPrefix,
  conversationId,
  renderActions,
  streamLogs,
  files,
}: {
  files?: ChatMessagesProps["results"];
  bubble: Bubble;
  position: BubblePosition;
  agent: Agent | null;
  anchorPrefix: string;
  conversationId: string;
  renderActions?: (id: string, content: string) => ReactNode;
  streamLogs: readonly string[];
}) {
  const {t, language} = usePreferences();
  const outgoing = bubble.role === "user";
  const sender = outgoing ? t("你") : (agent?.name ?? t("Agent"));
  return (
    <CsMessage
      id={`${anchorPrefix}-${bubble.id}`}
      model={{direction: outgoing ? "outgoing" : "incoming", position}}
      className={`chat-message chat-message-${bubble.role}${bubble.live ? " is-live" : ""}`}
    >
      <Avatar size="sm" className="chat-message-avatar">
        {outgoing ? <UserAvatar size={26} /> : agent ? <AgentAvatar agent={agent} size={26} /> : null}
      </Avatar>
      <CsMessage.Header
        sender={sender}
        sentTime={bubble.createdAt ? clockTime(bubble.createdAt, language) : ""}
      />
      <CsMessage.CustomContent>
        {!outgoing && bubble.reasoning && (
          <ReasoningBlock text={bubble.reasoning} streaming={bubble.live && !bubble.content} />
        )}
        {outgoing ? (
          <p className="chat-message-plain">{bubble.content}</p>
        ) : (
          <>
            <Markdown content={files?.length ? linkDeliveredFiles(bubble.content, files) : bubble.content} />
            {!!files?.length && <RunFiles results={files} />}
          </>
        )}
        {outgoing && !!bubble.attachments?.length && (
          <ul className="chat-tool-events" aria-label={t("附件")}>
            {bubble.attachments.map((attachment) => (
              <li key={attachment.id}>
                <span>{attachment.filename}</span>
                {attachment.has_original && (
                  <Button
                    type="link"
                    size="small"
                    onClick={() =>
                      void downloadMessageAttachment(
                        conversationId,
                        bubble.id,
                        attachment.id,
                        attachment.filename,
                      )
                    }
                  >
                    {t("下载")}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
        {!outgoing && bubble.verification && <VerificationSummary value={bubble.verification} />}
        {!outgoing && !!bubble.citations?.length && (
          <ul className="chat-tool-events" aria-label={t("引用来源")}>
            {bubble.citations.map((citation) => (
              <li key={citation.label}>
                <Link
                  to={`/knowledge?${new URLSearchParams({
                    base: citation.base_id,
                    doc: citation.document_id,
                    seq: String(citation.seq),
                    chunk: citation.chunk_id,
                  })}`}
                >
                  [{citation.label}] {citation.document}
                </Link>
              </li>
            ))}
          </ul>
        )}
        {!outgoing && bubble.live && streamLogs.length > 0 && <StreamLogBlock logs={streamLogs} />}
        {!outgoing && !bubble.live && <ReplySources content={bubble.content} />}
      </CsMessage.CustomContent>
      {outgoing && !bubble.live && conversationId && renderActions && (
        <CsMessage.Footer>
          <Button size="small" type="text" onClick={() => patchDesk(conversationId, {edit: bubble.id})}>
            {t("编辑并分叉")}
          </Button>
          <MessageMark cid={conversationId} mid={bubble.id} text={bubble.content} answer={false} />
        </CsMessage.Footer>
      )}
      {!outgoing && !bubble.live && renderActions && (
        <CsMessage.Footer>
          {renderActions(bubble.id, bubble.content)}
          {conversationId && (
            <MessageMark cid={conversationId} mid={bubble.id} text={bubble.content} answer />
          )}
        </CsMessage.Footer>
      )}
    </CsMessage>
  );
});

/**
 * 对话消息区。
 *
 * 气泡用 ChatScope 的 Message / Avatar / TypingIndicator 渲染，
 * 正文走项目自己的 Markdown 渲染器（不解析 HTML）。
 * 滚动容器仍是项目自己的 `.messages`——ChatScope 自带的 MessageList 把内容
 * 放在绝对定位且 overflow:hidden 的容器里，滚动行为不可控，这里不依赖它。
 */
export function ChatMessages({
  conversationId,
  messagesLoading,
  savedScrollTop,
  onScrollTopChange,
  messages,
  agent,
  busy,
  pendingText,
  runStartedAt,
  runProgress,
  streamText,
  streamReasoning = "",
  streamTools = [],
  runId,
  results = [],
  streamLogs,
  renderActions,
  latestReplyTools,
  children,
}: ChatMessagesProps) {
  const {t} = usePreferences();
  const scroller = useRef<HTMLDivElement>(null);
  const restoredConversation = useRef<string | undefined>(undefined);
  const anchorPrefix = useId();
  const locate = useTasks((s) => (conversationId ? s.byId[conversationId]?.locate : undefined));
  useEffect(() => {
    if (!locate || !conversationId || messagesLoading) return;
    const target = document.getElementById(`${anchorPrefix}-${locate}`);
    if (!target) return;
    target.scrollIntoView?.({block: "center"});
    target.animate?.([{outline: "2px solid var(--accent)"}, {outline: "2px solid transparent"}], 2400);
    patchDesk(conversationId, {locate: undefined});
  }, [locate, conversationId, messagesLoading, anchorPrefix]);
  const jumpSpace = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const [hasNewMessages, setHasNewMessages] = useState(false);
  const [away, setAway] = useState(false);
  const [activeQuestion, setActiveQuestion] = useState<string>();
  const [activeAnswer, setActiveAnswer] = useState<string>();

  // 历史气泡与运行中的临时气泡分开计算：流式增量只改后者，
  // 前者对象保持引用稳定，`BubbleRow` 的 memo 才能在每 token 的父级重渲染里跳过。
  const historyBubbles = useMemo<Bubble[]>(
    () =>
      messages
        .filter(
          (item) =>
            item.conversation_id === conversationId && (item.role === "user" || item.role === "assistant"),
        )
        .map((item) => ({
          id: item.id,
          role: item.role === "user" ? "user" : "assistant",
          content: item.content,
          reasoning: item.reasoning,
          createdAt: item.created_at,
          citations: item.citations,
          verification: item.verification,
          attachments: item.attachments,
        })),
    [messages, conversationId],
  );

  const tailBubbles = useMemo<Bubble[]>(() => {
    if (!busy) return NO_BUBBLES;
    const list: Bubble[] = [];
    if (pendingText) list.push({id: "pending-user", role: "user", content: pendingText, live: true});
    // 思考增量先于正文到达；两者都没有时用「正在思考」占位，不塞一个空气泡。
    if (streamText || streamReasoning)
      list.push({
        id: "streaming",
        role: "assistant",
        content: streamText,
        reasoning: streamReasoning,
        live: true,
      });
    return list;
  }, [busy, pendingText, streamText, streamReasoning]);

  // 没有临时气泡时直接复用历史数组，`positions` / `questions` 的 memo 也就不会失效。
  const bubbles = useMemo(
    () => (tailBubbles.length ? [...historyBubbles, ...tailBubbles] : historyBubbles),
    [historyBubbles, tailBubbles],
  );

  const positions = useMemo(() => bubblePositions(bubbles), [bubbles]);
  const questions = useMemo(() => bubbles.filter((bubble) => bubble.role === "user"), [bubbles]);
  const answers = useMemo(() => bubbles.filter((bubble) => bubble.role === "assistant"), [bubbles]);

  const last = bubbles.at(-1);
  const previousTail = useRef<Bubble | undefined>(undefined);
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const previous = previousTail.current;
    previousTail.current = last;
    if (restoredConversation.current !== conversationId) {
      setHasNewMessages(false);
      setAway(false);
      if (messagesLoading) {
        element.scrollTop = 0;
        return;
      }
      restoredConversation.current = conversationId;
      element.scrollTop = savedScrollTop === Infinity ? element.scrollHeight : (savedScrollTop ?? 0);
      setAway(element.scrollHeight - element.scrollTop - element.clientHeight > 120);
      following.current = element.scrollHeight - element.scrollTop - element.clientHeight <= 2;
      return;
    }
    if (messagesLoading) return;
    // 用内容增长前的滚动状态判断是否跟随，避免长回复把贴底用户误判为上翻。
    if (following.current && !jumpSpace.current?.style.height) {
      element.scrollTop = element.scrollHeight;
      return;
    }
    if (!last || element.scrollHeight - element.scrollTop - element.clientHeight <= 2) {
      setHasNewMessages(false);
    } else if (
      last.id !== previous?.id ||
      last.content !== previous.content ||
      last.reasoning !== previous.reasoning
    ) {
      setHasNewMessages(true);
    }
  }, [conversationId, messagesLoading, savedScrollTop, last]);

  const agentName = agent?.name ?? t("Agent");

  function jumpToBubble(id: string) {
    const container = scroller.current;
    const target = document.getElementById(`${anchorPrefix}-${id}`);
    if (!container || !target) return;
    const top =
      container.scrollTop + target.getBoundingClientRect().top - container.getBoundingClientRect().top - 8;
    const spacer = jumpSpace.current;
    if (spacer) {
      const extra = container.clientHeight + top - container.scrollHeight + spacer.offsetHeight;
      spacer.style.height = extra > 0 ? `${Math.ceil(extra)}px` : "";
    }
    container.scrollTo({top});
  }

  const transcriptClass = [
    "chat-transcript",
    questions.length && "has-question-nav",
    answers.length && "has-answer-nav",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={transcriptClass} data-chat-id={conversationId}>
      {conversationId && (
        <ConversationFind
          key={conversationId}
          id={conversationId}
          messages={messages}
          prefix={anchorPrefix}
        />
      )}
      <div
        className="messages chat-message-list"
        ref={scroller}
        onScroll={(event) => {
          if (restoredConversation.current !== conversationId) return;
          const {scrollTop, scrollHeight, clientHeight} = event.currentTarget;
          following.current = scrollHeight - scrollTop - clientHeight <= 2;
          setAway(scrollHeight - scrollTop - clientHeight > 120);
          if (following.current) {
            setHasNewMessages(false);
            if (jumpSpace.current) jumpSpace.current.style.height = "";
          }
          onScrollTopChange?.(following.current ? Infinity : scrollTop);
          const top = event.currentTarget.getBoundingClientRect().top + 12;
          setActiveQuestion(nearestRow(questions, anchorPrefix, top));
          setActiveAnswer(nearestRow(answers, anchorPrefix, top));
        }}
      >
        {bubbles.map((bubble, index) => {
          const virtual = historyBubbles.length > 80 && index < historyBubbles.length - 6;
          const row = (
            <BubbleRow
              key={bubble.id}
              bubble={bubble}
              files={
                !busy && index === bubbles.length - 1 && bubble.role === "assistant" ? results : undefined
              }
              position={positions[index] ?? "single"}
              agent={agent}
              anchorPrefix={virtual ? anchorPrefix + "-inner" : anchorPrefix}
              conversationId={conversationId}
              renderActions={renderActions}
              streamLogs={bubble.live ? streamLogs : NO_LOGS}
            />
          );
          if (virtual)
            return (
              <VirtualRow key={bubble.id} anchor={anchorPrefix + "-" + bubble.id} initial={index < 5}>
                {row}
              </VirtualRow>
            );
          return latestReplyTools && index === bubbles.length - 1 && bubble.role === "assistant" ? (
            <div key={bubble.id} className="chat-reply-with-tools">
              {row}
              {latestReplyTools}
            </div>
          ) : (
            row
          );
        })}
        {busy && (
          <CsMessage
            model={{direction: "incoming", position: "single"}}
            className="chat-message chat-message-assistant is-live"
          >
            <Avatar size="sm" className="chat-message-avatar">
              {agent ? <AgentAvatar agent={agent} size={26} /> : null}
            </Avatar>
            <CsMessage.Header sender={agentName} sentTime="" />
            <CsMessage.CustomContent>
              {runStartedAt == null ? (
                <TypingIndicator content={t("正在思考…")} />
              ) : (
                <ThinkingIndicator key={runStartedAt} startedAt={runStartedAt} progress={runProgress} />
              )}
              {runId && <TurnMetrics key={runId} runId={runId} turn={runProgress?.turn ?? 0} />}
              <RunFiles results={results} />
              <RunActivity tools={streamTools} logs={streamLogs} results={results} />
            </CsMessage.CustomContent>
          </CsMessage>
        )}
        {bubbles.at(-1)?.role !== "assistant" && latestReplyTools}
        {children}
        <div
          key={`${conversationId}:${questions.at(-1)?.id ?? ""}`}
          ref={jumpSpace}
          className="chat-question-jump-space"
          aria-hidden="true"
        />
      </div>
      {(hasNewMessages || away) && (
        <Button
          type="primary"
          className={hasNewMessages ? "chat-new-messages" : "chat-jump-latest"}
          onClick={() => {
            const element = scroller.current;
            if (!element) return;
            if (jumpSpace.current) jumpSpace.current.style.height = "";
            following.current = true;
            element.scrollTop = element.scrollHeight;
            onScrollTopChange?.(Infinity);
            setAway(false);
            setHasNewMessages(false);
          }}
        >
          <ArrowDown size={15} aria-hidden="true" />
          {hasNewMessages ? t("有新消息") : t("回到最新")}
        </Button>
      )}
      {answers.length > 0 && (
        <nav className="chat-answer-nav" aria-label={t("回答导航")}>
          {answers.map((answer, index) => {
            const anchor = `${anchorPrefix}-${answer.id}`;
            const preview = answer.content.trim().split("\n", 1)[0]?.slice(0, 100);
            const label = [t("第 {0} 轮回答", index + 1), preview].filter(Boolean).join(" · ");
            return (
              <Tooltip key={answer.id} title={preview || label}>
                <UnstyledButton
                  type="button"
                  aria-label={label}
                  aria-controls={anchor}
                  aria-current={
                    (
                      answers.some((item) => item.id === activeAnswer)
                        ? activeAnswer === answer.id
                        : index === 0
                    )
                      ? "location"
                      : undefined
                  }
                  onClick={() => {
                    jumpToBubble(answer.id);
                    setActiveAnswer(answer.id);
                  }}
                />
              </Tooltip>
            );
          })}
        </nav>
      )}
      {questions.length > 0 && (
        <nav className="chat-question-nav" aria-label={t("问答导航")}>
          {questions.map((question, index) => {
            const anchor = `${anchorPrefix}-${question.id}`;
            const preview = question.content.trim().split("\n", 1)[0]?.slice(0, 100);
            const label = [t("第 {0} 轮提问", index + 1), preview].filter(Boolean).join(" · ");
            return (
              <Tooltip key={question.id} title={preview || label}>
                <UnstyledButton
                  type="button"
                  aria-label={label}
                  aria-controls={anchor}
                  aria-current={
                    (
                      questions.some((item) => item.id === activeQuestion)
                        ? activeQuestion === question.id
                        : index === 0
                    )
                      ? "location"
                      : undefined
                  }
                  onClick={() => {
                    jumpToBubble(question.id);
                    setActiveQuestion(question.id);
                  }}
                />
              </Tooltip>
            );
          })}
        </nav>
      )}
    </div>
  );
}
