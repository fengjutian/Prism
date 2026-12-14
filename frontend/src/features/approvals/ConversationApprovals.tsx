import {useEffect, useState} from "react";
import {ApiError, api} from "../../api";
import {notifyPendingApproval} from "../../desktop/approvalNotifications";
import {usePreferences} from "../../preferences/Preferences";
import {Button, Space} from "@ui/kit";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import type {Approval} from "../../types";
import {ASK_USER_TOOL, AskUserForm} from "./ApprovalPanel";

export function ConversationApprovals({
  conversationId,
  approvalId,
}: {
  conversationId: string;
  approvalId?: string;
}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<Approval[]>([]);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [decidingId, setDecidingId] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);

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
  }, [conversationId, approvalId, revision]);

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

  async function decide(item: Approval, approve: boolean) {
    setBusy(true);
    setDecidingId(item.id);
    try {
      if (approve) await api.approve(item.id);
      else await api.reject(item.id, t("前端拒绝"));
      refresh();
    } catch (error) {
      onError(error);
      setRevision((value) => value + 1);
    } finally {
      setBusy(false);
      setDecidingId(null);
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
      {items.map((item) => (
        <section key={item.id} className="chat-approval-card">
          <h3>
            {decidingId === item.id
              ? t("任务续跑")
              : item.tool_name === ASK_USER_TOOL
                ? t("Agent 有问题想确认")
                : t("工具需要批准")}
          </h3>
          {item.tool_name === ASK_USER_TOOL ? (
            <AskUserForm
              item={item}
              busy={busy}
              onError={(error) => {
                onError(error);
                // The server may save the answer before resuming the run fails.
                // Reload pending items so an already answered card cannot be resubmitted.
                if (!(error instanceof ApiError && error.code === "run_cancelled")) {
                  refresh();
                }
              }}
              onAnswered={refresh}
              onStop={() => stop(item)}
              onSendingChange={(sending) => setDecidingId(sending ? item.id : null)}
            />
          ) : decidingId === item.id ? (
            <div className="chat-approval-running" role="status">
              <span>{t("正在处理审批并继续任务…")}</span>
              <Button size="small" onClick={() => void stop(item)}>
                {t("停止任务")}
              </Button>
            </div>
          ) : (
            <>
              <div>
                {item.tool_name}
                {item.current_step_title ? ` · ${item.current_step_title}` : ""}
              </div>
              <pre className="approval-args">{JSON.stringify(item.arguments, null, 2)}</pre>
              <Space>
                <Button type="primary" disabled={busy} onClick={() => void decide(item, true)}>
                  {(item.current_step ?? 0) + 1 < (item.total_steps ?? 1) ? t("批准本步") : t("批准并执行")}
                </Button>
                <Button disabled={busy} onClick={() => void decide(item, false)}>
                  {t("拒绝")}
                </Button>
              </Space>
            </>
          )}
        </section>
      ))}
    </>
  );
}
