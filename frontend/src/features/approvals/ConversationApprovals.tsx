import {useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {Button, Card, Space} from "../../shared/ui/kit";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import type {Approval} from "../../types";
import {ASK_USER_TOOL, AskUserForm} from "./ApprovalPanel";

export function ConversationApprovals({conversationId, approvalId}: {
  conversationId: string;
  approvalId?: string;
}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<Approval[]>([]);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);

  // biome-ignore lint/correctness/useExhaustiveDependencies: approvalId and revision trigger a fresh lookup.
  useEffect(() => {
    let active = true;
    setLoadFailed(false);
    void api.approvals("pending", conversationId).then(
      (page) => { if (active) setItems(page.items); },
      () => { if (active) setLoadFailed(true); },
    );
    return () => { active = false; };
  }, [conversationId, approvalId, revision]);

  const onError = (error: unknown) => useUi.getState().handle(error);
  const refresh = () => {
    setRevision((value) => value + 1);
    const chat = useChat.getState();
    if (chat.conversation?.id === conversationId) void chat.open(chat.conversation);
  };

  async function decide(item: Approval, approve: boolean) {
    setBusy(true);
    try {
      if (approve) await api.approve(item.id);
      else await api.reject(item.id, t("前端拒绝"));
      refresh();
    } catch (error) {
      onError(error);
      setRevision((value) => value + 1);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {loadFailed && approvalId && (
        <Button onClick={() => setRevision((value) => value + 1)}>{t("重新加载待处理事项")}</Button>
      )}
      {items.map((item) => (
        <Card key={item.id} className="approval-card" size="small"
          title={item.tool_name === ASK_USER_TOOL ? t("Agent 有问题想确认") : t("工具需要批准")}>
          {item.tool_name === ASK_USER_TOOL ? (
            <AskUserForm item={item} busy={busy} onError={onError} onAnswered={refresh} />
          ) : (
            <>
              <div>{item.tool_name}{item.current_step_title ? ` · ${item.current_step_title}` : ""}</div>
              <pre className="approval-args">{JSON.stringify(item.arguments, null, 2)}</pre>
              <Space>
                <Button type="primary" disabled={busy} onClick={() => void decide(item, true)}>
                  {(item.current_step ?? 0) + 1 < (item.total_steps ?? 1) ? t("批准本步") : t("批准并执行")}
                </Button>
                <Button disabled={busy} onClick={() => void decide(item, false)}>{t("拒绝")}</Button>
              </Space>
            </>
          )}
        </Card>
      ))}
    </>
  );
}
