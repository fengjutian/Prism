import {useEffect, useState} from "react";
import {create} from "zustand";
import {ApiError, api} from "../../api";
import {notifyPendingApproval} from "../../desktop/approvalNotifications";
import {usePreferences} from "../../preferences/Preferences";
import {usePolling} from "@shared/hooks/usePolling";
import {ApprovalArguments, unsafeMove} from "./ApprovalArguments";
import {Button, Inline} from "@prism/ui";
import {time} from "../../shared/format";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import type {Approval, RunEvent} from "../../types";
import {ASK_USER_TOOL, AskUserForm} from "./ApprovalPanel";

const useResumingApprovals = create<Partial<Record<string, Approval>>>(() => ({}));

export function ConversationApprovals({
  conversationId,
  approvalId,
}: {
  conversationId: string;
  approvalId?: string;
}) {
  const {t, language} = usePreferences();
  const openRunLogs = useUi((state) => state.openRunLogs);
  const [items, setItems] = useState<Approval[]>([]);
  const [revision, setRevision] = useState(0);
  const resuming = useResumingApprovals((state) => state[conversationId]);
  const busy = resuming !== undefined;
  const setResuming = (item?: Approval) => {
    useResumingApprovals.setState((state) => {
      const next = {...state};
      if (item) next[conversationId] = item;
      else delete next[conversationId];
      return next;
    }, true);
  };
  const [loadFailed, setLoadFailed] = useState(false);
  const [resumeError, setResumeError] = useState<{conversationId: string; lookup: string} | null>(null);
  const [latestEvent, setLatestEvent] = useState<RunEvent | null>(null);
  const resumeRunId = resuming?.run_id;

  // biome-ignore lint/correctness/useExhaustiveDependencies: reset progress when the resumed run changes.
  useEffect(() => {
    setLatestEvent(null);
  }, [resumeRunId]);
  usePolling(
    async () => {
      if (!resumeRunId) return;
      try {
        const page = await api.runLogs({runId: resumeRunId, eventType: "", limit: 1, offset: 0});
        setLatestEvent(page.items[0] ?? null);
      } catch {
        // The answer request remains the source of truth if progress lookup fails.
      }
    },
    2500,
    Boolean(resumeRunId),
  );

  const progress = latestEvent?.run_id === resumeRunId ? latestEvent : null;
  const progressTool = progress?.payload.tool;
  const progressIteration = progress?.payload.iteration;
  const progressStatus = progress?.payload.status;

  // biome-ignore lint/correctness/useExhaustiveDependencies: approvalId and revision trigger a fresh lookup.
  useEffect(() => {
    let active = true;
    setLoadFailed(false);
    void api.approvals("pending", conversationId).then(
      (page) => {
        if (!active) return;
        setItems(page.items);
        for (const item of page.items) {
          notifyPendingApproval({
            approval_id: item.id,
            tool: item.tool_name,
            step: (item.current_step ?? 0) + 1,
          });
        }
      },
      () => {
        if (active) setLoadFailed(true);
      },
    );
    return () => {
      active = false;
    };
  }, [conversationId, approvalId, revision, busy]);

  const onError = (error: unknown) => {
    if (error instanceof ApiError && error.code === "run_cancelled") {
      useUi.getState().setNotice(t("任务已停止"));
      refresh();
      return;
    }
    useUi.getState().handle(error);
  };
  const refresh = () => {
    setRevision((value) => value + 1);
    const chat = useChat.getState();
    if (chat.conversation?.id === conversationId) void chat.open(chat.conversation);
  };

  async function decide(item: Approval, action: "approve" | "reject" | "replan") {
    setResuming(item);
    try {
      if (action === "approve") await api.approve(item.id);
      else
        await api.reject(
          item.id,
          action === "replan"
            ? t("用户拒绝本次操作。保留已有成果，不要重复该操作。请重新规划并说明替代方案及其必要性。")
            : t("前端拒绝"),
        );
      refresh();
    } catch (error) {
      onError(error);
      setRevision((value) => value + 1);
    } finally {
      setResuming();
    }
  }

  async function stop(item: Approval) {
    try {
      await api.cancelChatRun(conversationId, item.run_id);
    } catch (error) {
      onError(error);
    }
  }

  return (
    <>
      {loadFailed && approvalId && (
        <Button onClick={() => setRevision((value) => value + 1)}>{t("重新加载待处理事项")}</Button>
      )}
      {resumeError?.conversationId === conversationId && !busy && (
        <section className="chat-approval-card chat-resume">
          <div className="chat-approval-running" role="status">
            <span>{t("任务续跑失败")}</span>
            <Button type="link" className="run-log-trigger" onClick={() => openRunLogs(resumeError.lookup)}>
              {t("查看运行日志")}
            </Button>
          </div>
        </section>
      )}
      {resuming && (
        <section className="chat-approval-card chat-resume">
          <div className="chat-approval-running" role="status">
            <div className="chat-resume-text">
              {t(
                resuming.tool_name === ASK_USER_TOOL
                  ? "已提交回答，Agent 正在继续任务…"
                  : "正在处理审批并继续任务…",
              )}
              {progress && (
                <div className="chat-resume-detail" title={time(progress.created_at, language)}>
                  {typeof progressIteration === "number" && <>{t("第 {0} 轮", progressIteration)} · </>}
                  {typeof progressTool === "string" ? progressTool : progress.type}
                  {typeof progressStatus === "string" && <> · {progressStatus}</>}
                </div>
              )}
            </div>
            <Button type="link" className="run-log-trigger" onClick={() => openRunLogs(resuming.run_id)}>
              {t("查看运行日志")}
            </Button>
            <Button size="small" onClick={() => void stop(resuming)}>
              {t("停止任务")}
            </Button>
          </div>
        </section>
      )}
      {items.map((item) => (
        <section key={item.id} className="chat-approval-card" hidden={resuming?.id === item.id}>
          <h3>{item.tool_name === ASK_USER_TOOL ? t("Agent 有问题想确认") : t("工具需要批准")}</h3>
          {item.tool_name === ASK_USER_TOOL ? (
            <AskUserForm
              item={item}
              busy={busy}
              onError={(error) => {
                if (error instanceof ApiError && error.status >= 500) {
                  setResumeError({
                    conversationId,
                    lookup: error.message.match(/\breq_[a-zA-Z0-9_-]+\b/)?.[0] ?? item.run_id,
                  });
                }
                onError(error);
                // The server may save the answer before resuming the run fails.
                // Reload pending items so an already answered card cannot be resubmitted.
                if (!(error instanceof ApiError && error.code === "run_cancelled")) {
                  refresh();
                }
              }}
              onAnswered={refresh}
              onStop={() => stop(item)}
              onSendingChange={(sending) => {
                if (sending) setResumeError(null);
                setResuming(sending ? item : undefined);
              }}
            />
          ) : (
            <>
              <div>
                {item.tool_name}
                {item.current_step_title && item.current_step_title !== item.tool_name
                  ? ` · ${item.current_step_title}`
                  : ""}
              </div>
              <ApprovalArguments item={item} />
              <Inline wrap>
                <Button
                  type="primary"
                  disabled={busy || unsafeMove(item)}
                  onClick={() => void decide(item, "approve")}
                >
                  {(item.current_step ?? 0) + 1 < (item.total_steps ?? 1) ? t("批准本步") : t("批准并执行")}
                </Button>
                <Button disabled={busy} onClick={() => void decide(item, "reject")}>
                  {t("拒绝")}
                </Button>
                <Button disabled={busy} onClick={() => void decide(item, "replan")}>
                  {t("拒绝并要求重新规划")}
                </Button>
              </Inline>
            </>
          )}
        </section>
      ))}
    </>
  );
}
