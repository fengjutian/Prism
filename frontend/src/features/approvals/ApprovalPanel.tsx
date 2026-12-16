import {Disclosure, DisclosureSummary} from "@prism/ui";
import {useEffect, useState} from "react";
import {MessageCircleQuestion} from "lucide-react";
import {Button, Card, Empty, Input, List, Space, Tabs, Tag, Typography} from "@prism/ui";
import {api} from "../../api";
import type {Approval, BridgeApprovalGroup} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {type AskOption, readQuestions} from "./questions";

export const ASK_USER_TOOL = "ask_user_question";

/**
 * `ask_user_question` 的回答表单。
 *
 * 和普通审批共用「待处理」列表，但提交走 `/answer`：答案作为那次工具调用的
 * 结果回灌给模型，而不是执行工具本体。
 */
export function AskUserForm({
  item,
  busy,
  onError,
  onAnswered,
  onStop,
  onSendingChange,
}: {
  item: Approval;
  busy: boolean;
  onError: (err: unknown) => void;
  onAnswered: () => void;
  onStop?: () => Promise<void>;
  onSendingChange?: (sending: boolean) => void;
}) {
  const {t} = usePreferences();
  const questions = readQuestions(item.arguments ?? {});
  const [values, setValues] = useState<Record<number, string>>({});
  const [sending, setSending] = useState(false);
  if (!questions) return null;

  if (sending && onStop) {
    return (
      <div className="chat-approval-running" role="status">
        <span>{t("已提交回答，Agent 正在继续任务…")}</span>
        <Button size="small" onClick={() => void onStop()}>
          {t("停止任务")}
        </Button>
      </div>
    );
  }

  function pick(index: number, option: AskOption, multiSelect: boolean) {
    setValues((current) => {
      if (!multiSelect) return {...current, [index]: option.label};
      const selected = (current[index] ?? "")
        .split(", ")
        .map((value) => value.trim())
        .filter(Boolean);
      const next = selected.includes(option.label)
        ? selected.filter((value) => value !== option.label)
        : [...selected, option.label];
      return {...current, [index]: next.join(", ")};
    });
  }

  const submit = async () => {
    setSending(true);
    onSendingChange?.(true);
    try {
      await api.answerApproval(
        item.id,
        questions.map((question, index) => ({
          question: question.question,
          answer: values[index] ?? "",
        })),
      );
      onAnswered();
    } catch (err) {
      onError(err);
    } finally {
      setSending(false);
      onSendingChange?.(false);
    }
  };

  return (
    <div className="approval-ask">
      {questions.map((question, index) => (
        <fieldset className="approval-ask-item" key={question.question}>
          <legend>
            {question.header && <span>{question.header}</span>}
            {question.question}
          </legend>
          {question.options.length > 0 && (
            <div className="approval-ask-options">
              {question.options.map((option) => {
                const selected = (values[index] ?? "").split(", ").includes(option.label);
                return (
                  <Button
                    key={option.label}
                    size="small"
                    aria-pressed={selected}
                    title={option.description}
                    onClick={() => pick(index, option, question.multi_select)}
                  >
                    {option.label}
                  </Button>
                );
              })}
            </div>
          )}
          {onStop && question.options.length > 0 ? (
            <Disclosure className="chat-approval-custom">
              <DisclosureSummary>{t("自定义回答")}</DisclosureSummary>
              <Input
                aria-label={question.question}
                placeholder={t("输入回答")}
                onChange={(event) => setValues((current) => ({...current, [index]: event.target.value}))}
              />
            </Disclosure>
          ) : (
            <Input
              value={values[index] ?? ""}
              aria-label={question.question}
              placeholder={t("输入回答")}
              onChange={(event) => setValues((current) => ({...current, [index]: event.target.value}))}
            />
          )}
        </fieldset>
      ))}
      <Button type="primary" disabled={busy || sending} onClick={() => void submit()}>
        {t(sending ? "正在继续任务…" : "提交回答")}
      </Button>
    </div>
  );
}

/**
 * 远程（另一台实例）的待审批。
 *
 * 只在「待审批」页出现；数据从本机 API 转发，批准/拒绝也是对端执行的——
 * 本机只负责把决定送过去，不复制对端的运行状态。
 */
function RemoteApprovals({
  onError,
  revision,
  onChanged,
}: {
  onError: (err: unknown) => void;
  revision: number;
  onChanged: () => void;
}) {
  const {t} = usePreferences();
  const [groups, setGroups] = useState<BridgeApprovalGroup[]>([]);
  const [busy, setBusy] = useState("");

  // biome-ignore lint/correctness/useExhaustiveDependencies: revision 是刷新信号
  useEffect(() => {
    let current = true;
    api
      .bridgeApprovals()
      .then((result) => {
        if (current) setGroups(result.filter((group) => group.approvals.length > 0));
      })
      .catch(() => {
        // Bridge 未开启 / 没有连接：这一段整体不出现，不打扰本地审批。
        if (current) setGroups([]);
      });
    return () => {
      current = false;
    };
  }, [revision]);

  if (groups.length === 0) return null;

  async function decide(group: BridgeApprovalGroup, approvalId: string, action: "approve" | "reject") {
    setBusy(approvalId);
    try {
      await api.decideBridgeApproval(group.connection_id, approvalId, action);
      onChanged();
    } catch (err) {
      onError(err);
    } finally {
      setBusy("");
    }
  }

  return (
    <Card size="small" title={t("远程待审批")} style={{marginBottom: 12}}>
      <Space direction="vertical" style={{width: "100%"}} size="small">
        {groups.map((group) =>
          group.approvals.map((approval) => {
            const id = String(approval.id ?? "");
            return (
              <Space key={`${group.connection_id}-${id}`} wrap>
                <Tag color="blue">{group.connection_name}</Tag>
                <Typography.Text strong>
                  {String(approval.tool_name ?? approval.tool ?? "tool")}
                </Typography.Text>
                <Typography.Text type="secondary">{id}</Typography.Text>
                <Button
                  size="small"
                  type="primary"
                  loading={busy === id}
                  onClick={() => void decide(group, id, "approve")}
                >
                  {t("代为批准")}
                </Button>
                <Button size="small" loading={busy === id} onClick={() => void decide(group, id, "reject")}>
                  {t("代为拒绝")}
                </Button>
              </Space>
            );
          }),
        )}
      </Space>
    </Card>
  );
}

const approvalTabs = [
  {key: "pending", label: "待审批"},
  {key: "approved", label: "已批准"},
  {key: "rejected", label: "已拒绝"},
  {key: "expired", label: "已过期"},
];

export function ApprovalPanel({
  onError,
  onChanged,
}: {
  onError: (err: unknown) => void;
  onChanged?: () => void;
}) {
  const {t, language} = usePreferences();
  const [items, setItems] = useState<Approval[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [activeTab, setActiveTab] = useState("pending");
  const [revision, setRevision] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: revision 是手动刷新信号，效果体内无需读取
  useEffect(() => {
    let current = true;
    api
      .approvals(activeTab)
      .then((page) => {
        if (current) setItems(page.items);
      })
      .catch((err) => {
        if (current) onError(err);
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [activeTab, revision, onError]);

  function reload() {
    setLoading(true);
    setRevision((value) => value + 1);
  }

  async function decide(item: Approval, action: "approve" | "reject") {
    setBusy(true);
    try {
      if (action === "approve") await api.approve(item.id);
      else await api.reject(item.id, t("前端拒绝"));
      reload();
      onChanged?.();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-page">
      <Tabs
        className="workspace-tabs"
        activeKey={activeTab}
        onChange={(key) => {
          if (key === activeTab) return;
          setItems([]);
          setLoading(true);
          setActiveTab(key);
        }}
        items={approvalTabs.map(({key, label}) => ({
          key,
          label: t(label),
          children:
            key === activeTab ? (
              <div className="workspace-tabs-pane">
                <Space wrap style={{marginBottom: 12}}>
                  <Button onClick={reload} disabled={busy || loading}>
                    {t("刷新")}
                  </Button>
                </Space>
                {activeTab === "pending" && (
                  <Typography.Paragraph type="secondary">
                    {t(
                      "标记了「需要审批」的工具，在真正执行前会停下来等人确认。 批准后工具执行，并从检查点续跑同一次运行；拒绝则把结果告诉模型，让它自行收尾。",
                    )}
                  </Typography.Paragraph>
                )}

                {activeTab === "pending" && (
                  <RemoteApprovals onError={onError} revision={revision} onChanged={reload} />
                )}

                <List
                  loading={loading ? "skeleton" : false}
                  dataSource={items}
                  locale={{
                    emptyText: (
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        description={t(
                          activeTab === "pending" ? "没有待审批的调用。" : "没有此状态的审批记录。",
                        )}
                      />
                    ),
                  }}
                  renderItem={(item) => (
                    <Card
                      className={
                        item.tool_name === ASK_USER_TOOL
                          ? "approval-card approval-question-card"
                          : "approval-card"
                      }
                      size="small"
                      style={{marginBottom: 12}}
                      title={
                        item.tool_name === ASK_USER_TOOL ? (
                          <span className="approval-question-title">
                            <MessageCircleQuestion size={18} aria-hidden="true" />
                            {t("会话提问")}
                          </span>
                        ) : (
                          <b>{item.tool_name}</b>
                        )
                      }
                      extra={
                        <Typography.Text type="secondary">{time(item.created_at, language)}</Typography.Text>
                      }
                    >
                      <Space wrap style={{marginBottom: 8}}>
                        {item.tool_name !== ASK_USER_TOOL && (
                          <Tag color="blue">
                            {t("第")} {item.current_step != null ? item.current_step + 1 : 1}/
                            {item.total_steps ?? 1} {t("步")}
                            {item.current_step_title ? ` · ${item.current_step_title}` : ""}
                          </Tag>
                        )}
                        {item.expires_at && (
                          <Tag color="orange">
                            {t("截止")} {time(item.expires_at, language)}
                          </Tag>
                        )}
                      </Space>
                      {activeTab === "pending" && item.tool_name === ASK_USER_TOOL ? (
                        <AskUserForm
                          item={item}
                          busy={busy || loading}
                          onError={onError}
                          onAnswered={() => {
                            reload();
                            onChanged?.();
                          }}
                        />
                      ) : (
                        <pre className="approval-args">{JSON.stringify(item.arguments, null, 2)}</pre>
                      )}
                      {activeTab === "pending" && item.tool_name !== ASK_USER_TOOL ? (
                        <Space wrap>
                          <Button
                            type="primary"
                            disabled={busy || loading}
                            onClick={() => void decide(item, "approve")}
                          >
                            {(item.current_step ?? 0) + 1 < (item.total_steps ?? 1)
                              ? t("批准本步")
                              : t("批准并执行")}
                          </Button>
                          <Button disabled={busy || loading} onClick={() => void decide(item, "reject")}>
                            {t("拒绝")}
                          </Button>
                        </Space>
                      ) : null}
                      {activeTab !== "pending" ? (
                        <Space wrap>
                          {item.decided_at && (
                            <Typography.Text type="secondary">
                              {time(item.decided_at, language)}
                            </Typography.Text>
                          )}
                          {item.decided_by && <Typography.Text>{item.decided_by}</Typography.Text>}
                          {item.reason && <Typography.Text>{item.reason}</Typography.Text>}
                        </Space>
                      ) : null}
                    </Card>
                  )}
                />
              </div>
            ) : null,
        }))}
      />
    </div>
  );
}
