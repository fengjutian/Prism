import {Button, Drawer, Tag} from "@prism/ui";
import {Activity, Layers, ShieldCheck} from "lucide-react";
import "./conversation-activity.css";
import {useEffect, useMemo, useState} from "react";
import {api, request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import type {ToolResultEntry} from "../../types";
import {VerificationSummary} from "./messages/VerificationSummary";
import {ContextUsage} from "./HistoryAndUsage";
import {findSlashCommand, loadSlashCatalog} from "./slash/slashCommands";

type Snapshot = {
  message_count: number;
  summary_message_count: number;
  run?: {
    run_id: string;
    status: string;
    duration_ms: number | null;
    prompt_tokens: number | null;
    completion_tokens: number | null;
    error_code?: string;
  };
};

type Facts = {artifacts: {id: string; path: string}[]; images_attached: number; images_skipped: number};
type Check = {tool: string; status: string; ok?: boolean; matched?: boolean};

function Delivery({runId}: {runId: string}) {
  const {t} = usePreferences();
  const [facts, setFacts] = useState<Facts | null>();
  const [checks, setChecks] = useState<Check[] | null>();
  useEffect(() => {
    let active = true;
    const base = `/runs/${encodeURIComponent(runId)}`;
    void request<Facts>(`${base}/delivery-facts`)
      .then((value) => {
        if (active) setFacts(value);
      })
      .catch(() => {
        if (active) setFacts(null);
      });
    void request<{items: Check[]}>(`${base}/preview-checks`)
      .then((value) => {
        if (active) setChecks(value.items);
      })
      .catch(() => {
        if (active) setChecks(null);
      });
    return () => {
      active = false;
    };
  }, [runId]);
  const failed =
    checks?.filter(
      (c) => c.ok === false || c.matched === false || ["failed", "denied", "error"].includes(c.status),
    ) ?? [];
  const passed =
    checks?.filter(
      (c) => c.status === "succeeded" && !failed.includes(c) && (c.ok === true || c.matched === true),
    ) ?? [];
  return (
    <>
      {facts && (
        <div>
          {t("交付产物")} · {facts.artifacts.length}
          {facts.artifacts.length > 0 && (
            <ul>
              {facts.artifacts.map((a) => (
                <li key={a.id}>{a.path}</li>
              ))}
            </ul>
          )}
          {facts.images_attached + facts.images_skipped > 0 && (
            <div>
              {t("已送入模型的图片")} {facts.images_attached} · {t("跳过")} {facts.images_skipped}
            </div>
          )}
        </div>
      )}
      {checks && (
        <div>
          {t("预览检查")} ·{" "}
          {checks.length === 0 ? (
            t("暂无记录")
          ) : (
            <>
              {t("通过")} {passed.length} · {t("未通过")} {failed.length} · {t("未判定")}{" "}
              {checks.length - passed.length - failed.length}
              {failed.length > 0 && <p>{[...new Set(failed.map((c) => c.tool))].join(", ")}</p>}
            </>
          )}
        </div>
      )}
      {(facts === null || checks === null) && <small>{t("部分运行记录无法读取。")}</small>}
    </>
  );
}

export function ConversationActivity({
  id,
  tools,
  disabled,
}: {
  id: string;
  tools: ToolResultEntry[];
  disabled: boolean;
}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<Snapshot | null>();
  const [revision, refresh] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  const [commandError, setCommandError] = useState(false);
  const [confirming, setConfirming] = useState(false);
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
    setConfirming(false);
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
  const title = t("会话概览");
  const run = status?.run;
  const failed = tools.filter((tool) => ["failed", "error", "denied"].includes(tool.status));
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
        {busy && progress ? t("第 {0} 轮", progress.turn) : null}
      </Button>
      <Drawer
        open={open}
        title={title}
        placement="right"
        onClose={() => {
          setConfirming(false);
          setOpen(false);
        }}
      >
        <div className="conversation-activity">
          <section>
            <h3>
              <Layers size={16} aria-hidden="true" />
              {t("上下文")}
            </h3>
            <div className="activity-budget">
              {open && run?.run_id && <ContextUsage key={run.run_id} runId={run.run_id} />}
            </div>
            <dl className="activity-counts">
              <div>
                <dt>{t("消息")}</dt>
                <dd>{messages.length.toLocaleString()}</dd>
              </div>
              <div>
                <dt>{t("正文字符")}</dt>
                <dd>{totals.chars.toLocaleString()}</dd>
              </div>
              <div>
                <dt>{t("附件")}</dt>
                <dd>{totals.files.toLocaleString()}</dd>
              </div>
            </dl>
            {status && (
              <div className="activity-row">
                <span>{t("摘要覆盖消息")}</span>
                <b>
                  {status.summary_message_count} / {status.message_count}
                </b>
              </div>
            )}
            {!busy && status === undefined && <small>{t("正在读取…")}</small>}
            {status === null && (
              <Button size="small" onClick={() => refresh((n) => n + 1)}>
                {t("重新读取状态")}
              </Button>
            )}
            {confirming ? (
              <>
                <small>{t("可能调用一次模型，原始消息会保留。")}</small>
                <div>
                  <Button
                    type="primary"
                    disabled={disabled || busy || !messages.length}
                    onClick={() => void compact()}
                  >
                    {t("确认压缩")}
                  </Button>
                  <Button type="text" onClick={() => setConfirming(false)}>
                    {t("取消")}
                  </Button>
                </div>
              </>
            ) : (
              <Button disabled={disabled || busy || !messages.length} onClick={() => setConfirming(true)}>
                {t("压缩上下文")}
              </Button>
            )}
            {commandError && <small role="alert">{t("压缩命令不可用")}</small>}
          </section>
          <section>
            <h3>
              <Activity size={16} aria-hidden="true" />
              {busy ? t("实时进度") : t("最近运行")}
            </h3>
            {busy && started && (
              <div role="status">
                {elapsed}s · {current ?? (progress?.output === "answer" ? t("生成回答") : t("处理中"))}
              </div>
            )}
            {!busy && run && (
              <>
                <div className="activity-row">
                  <Tag
                    color={
                      run.status === "succeeded" ? "success" : run.status === "failed" ? "error" : "default"
                    }
                  >
                    {run.status === "succeeded"
                      ? t("运行成功")
                      : run.status === "failed"
                        ? t("运行失败")
                        : run.status}
                  </Tag>
                  {run.error_code}
                  {run.duration_ms != null && (
                    <span>
                      {t("耗时")} {(run.duration_ms / 1000).toFixed(1)} s
                    </span>
                  )}
                </div>
                <div className="activity-row">
                  <span>{t("已上报 Token")}</span>
                  <span>
                    {t("输入")} <b>{run.prompt_tokens?.toLocaleString() ?? "—"}</b> · {t("输出")}{" "}
                    <b>{run.completion_tokens?.toLocaleString() ?? "—"}</b>
                  </span>
                </div>
                {run.run_id && <Delivery key={run.run_id} runId={run.run_id} />}
              </>
            )}
            {interrupted && <div>{interrupted.message}</div>}
            {tools.length > 0 && (
              <>
                <div>
                  {t("工具结果")} · {t("成功")} {successes} · {t("失败或拒绝")} {failed.length}
                </div>
                <ol style={{margin: 0, paddingInlineStart: 24, maxHeight: "32vh", overflowY: "auto"}}>
                  {tools.map((tool, i) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: append-only events may share a timestamp
                    <li key={`${tool.completedAt}-${i}`}>
                      {tool.tool}{" "}
                      <Tag
                        color={
                          tool.status === "succeeded"
                            ? "success"
                            : failed.includes(tool)
                              ? "error"
                              : "default"
                        }
                      >
                        {tool.status}
                      </Tag>{" "}
                      {tool.errorCode}
                    </li>
                  ))}
                  {current && (
                    <li>
                      {current} · {t("执行中")}
                    </li>
                  )}
                </ol>
              </>
            )}
          </section>
          <section>
            <h3>
              <ShieldCheck size={16} aria-hidden="true" />
              {t("最后一条回复核验")}
            </h3>
            {!busy && !interrupted && last?.role === "assistant" && last.verification ? (
              <VerificationSummary value={last.verification} />
            ) : (
              <small>{t("当前回复暂无核验记录。")}</small>
            )}
          </section>
        </div>
      </Drawer>
    </>
  );
}
