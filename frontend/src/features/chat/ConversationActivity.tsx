import {Button, Drawer, Popconfirm, Tag} from "@prism/ui";
import {Activity} from "lucide-react";
import {useEffect, useMemo, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import type {ToolResultEntry} from "../../types";
import {VerificationSummary} from "./messages/VerificationSummary";
import {findSlashCommand, loadSlashCatalog} from "./slash/slashCommands";

type Snapshot = {
  message_count: number;
  summary_message_count: number;
  run?: {
    status: string;
    duration_ms: number | null;
    prompt_tokens: number | null;
    completion_tokens: number | null;
    error_code?: string;
  };
};

export function ConversationActivity({
  id,
  tools,
  disabled,
}: {
  id: string;
  tools: ToolResultEntry[];
  disabled: boolean;
}) {
  const {language} = usePreferences();
  const en = language === "en";
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<Snapshot | null>();
  const [revision, refresh] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  const [commandError, setCommandError] = useState(false);
  const messages = useChat((s) => s.messages);
  const progress = useChat((s) => s.runProgress);
  const started = useChat((s) => s.runStartedAt);
  const busy = useChat((s) => s.busy);
  const interrupted = useChat((s) => s.interruptedReply);
  const last = messages.at(-1);
  const totals = useMemo(
    () =>
      messages.reduce(
        (acc, m) => {
          acc.chars += m.content.length;
          acc.files += m.attachments?.length ?? 0;
          return acc;
        },
        {chars: 0, files: 0},
      ),
    [messages],
  );
  useEffect(() => {
    if (!open || !started || !busy) return;
    const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - started) / 1000)));
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [open, started, busy]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: Refresh on manual request and when the run settles.
  useEffect(() => {
    setStatus(undefined);
    if (!open || busy) return;
    let active = true;
    api
      .executeSlashCommand("status", id)
      .then(({data}) => {
        if (active) setStatus(data?.conversation_id === id ? (data as Snapshot) : null);
      })
      .catch(() => {
        if (active) setStatus(null);
      });
    return () => {
      active = false;
    };
  }, [open, id, busy, revision]);
  async function compact() {
    setCommandError(false);
    if (!findSlashCommand("compact")) await loadSlashCatalog();
    const spec = findSlashCommand("compact");
    const state = useChat.getState();
    if (state.conversation?.id !== id || state.busy) return;
    if (!spec) {
      setCommandError(true);
      return;
    }
    if (await state.executeSlash(spec)) setOpen(false);
  }
  const title = en ? "Conversation activity" : "会话概览";
  const run = status?.run;
  const failed = tools.filter((t) => ["failed", "error", "denied"].includes(t.status));
  const successes = tools.filter((t) => t.status === "succeeded").length;
  const current = progress?.tool && !progress.status ? progress.tool : null;
  return (
    <>
      <Button
        size="small"
        type="text"
        aria-label={title}
        title={title}
        icon={<Activity size={16} />}
        onClick={() => setOpen(true)}
      >
        {busy && progress ? (en ? "Turn " : "第 ") + progress.turn + (en ? "" : " 轮") : null}
      </Button>
      <Drawer open={open} title={title} placement="right" onClose={() => setOpen(false)}>
        <section style={{display: "grid", gap: 12, overflowWrap: "anywhere"}}>
          <strong>{en ? "Context" : "上下文"}</strong>
          <div>
            {messages.length} {en ? "messages" : "条消息"} · {totals.chars.toLocaleString()}{" "}
            {en ? "text characters" : "正文字符"} · {totals.files} {en ? "attachments" : "个附件"}
          </div>
          {status && (
            <div>
              {en ? "Summarized messages" : "摘要覆盖消息"} {status.summary_message_count} /{" "}
              {status.message_count}
            </div>
          )}
          {!busy && status === undefined && <small>{en ? "Loading…" : "正在读取…"}</small>}
          {status === null && (
            <Button size="small" onClick={() => refresh((n) => n + 1)}>
              {en ? "Reload status" : "重新读取状态"}
            </Button>
          )}
          <Popconfirm
            title={en ? "Summarize older messages?" : "压缩较早的消息？"}
            description={
              en
                ? "May call the model once. Original messages are retained."
                : "可能调用一次模型，原始消息会保留。"
            }
            onConfirm={() => void compact()}
          >
            <Button disabled={disabled || busy || !messages.length}>
              {en ? "Compact context" : "压缩上下文"}
            </Button>
          </Popconfirm>
          {commandError && <small role="alert">{en ? "Command unavailable" : "压缩命令不可用"}</small>}
          <strong>{busy ? (en ? "Live progress" : "实时进度") : en ? "Latest run" : "最近运行"}</strong>
          {busy && started && (
            <div role="status">
              {elapsed}s ·{" "}
              {current ??
                (progress?.output === "answer"
                  ? en
                    ? "Writing"
                    : "生成回答"
                  : en
                    ? "Processing"
                    : "处理中")}
            </div>
          )}
          {!busy && run && (
            <>
              <div>
                {run.status} {run.error_code}{" "}
                {run.duration_ms != null && " · " + (run.duration_ms / 1000).toFixed(1) + "s"}
              </div>
              <div>
                {en ? "Reported tokens · input" : "已上报 Token · 输入"} {run.prompt_tokens ?? "—"} /{" "}
                {en ? "output" : "输出"} {run.completion_tokens ?? "—"}
              </div>
            </>
          )}
          {interrupted && <div>{interrupted.message}</div>}
          {tools.length > 0 && (
            <>
              <div>
                {en ? "Tool results" : "工具结果"} · {en ? "Succeeded" : "成功"} {successes} ·{" "}
                {en ? "Failed or denied" : "失败或拒绝"} {failed.length}
              </div>
              <ol style={{margin: 0, paddingInlineStart: 24, maxHeight: "32vh", overflowY: "auto"}}>
                {tools.map((tool, i) => (
                  <li key={tool.completedAt + "-" + i}>
                    {tool.tool}{" "}
                    <Tag
                      color={
                        tool.status === "succeeded" ? "success" : failed.includes(tool) ? "error" : "default"
                      }
                    >
                      {tool.status}
                    </Tag>{" "}
                    {tool.errorCode}
                  </li>
                ))}
                {current && (
                  <li>
                    {current} · {en ? "Running" : "执行中"}
                  </li>
                )}
              </ol>
            </>
          )}
          <strong>{en ? "Latest reply verification" : "最后一条回复核验"}</strong>
          {!busy && !interrupted && last?.role === "assistant" && last.verification ? (
            <VerificationSummary value={last.verification} />
          ) : (
            <small>{en ? "No verification record for this reply." : "当前回复暂无核验记录。"}</small>
          )}
        </section>
      </Drawer>
    </>
  );
}
