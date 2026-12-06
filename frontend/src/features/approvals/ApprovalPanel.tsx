import {useEffect, useState} from "react";
import {Button, Card, Empty, Input, List, Space, Tabs, Tag, Typography} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Approval, BridgeApprovalGroup} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

const ASK_USER_TOOL = "ask_user_question";

interface AskOption {
  label: string;
  description?: string;
}

interface AskQuestion {
  question: string;
  header?: string;
  options: AskOption[];
  multi_select: boolean;
}

/** 从审批参数里读出问题；形状不对返回 null，退回普通审批界面。 */
function readQuestions(arguments_: Record<string, unknown>): AskQuestion[] | null {
  const raw = arguments_.questions;
  if (!Array.isArray(raw) || raw.length === 0) return null;
  const questions: AskQuestion[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") return null;
    const record = entry as Record<string, unknown>;
    if (typeof record.question !== "string") return null;
    const options: AskOption[] = [];
    if (Array.isArray(record.options)) {
      for (const option of record.options) {
        if (!option || typeof option !== "object") continue;
        const item = option as Record<string, unknown>;
        if (typeof item.label !== "string") continue;
        options.push({
          label: item.label,
          description: typeof item.description === "string" ? item.description : undefined,
        });
      }
    }
    questions.push({
      question: record.question,
      header: typeof record.header === "string" ? record.header : undefined,
      options,
      multi_select: record.multi_select === true,
    });
  }
  return questions;
}

/**
 * `ask_user_question` 的回答表单。
 *
 * 和普通审批共用「待处理」列表，但提交走 `/answer`：答案作为那次工具调用的
 * 结果回灌给模型，而不是执行工具本体。
 */
function AskUserForm({
  item,
  busy,
  onError,
  onAnswered,
}: {
  item: Approval;
  busy: boolean;
  onError: (err: unknown) => void;
  onAnswered: () => void;
}) {
  const {t} = usePreferences();
  const questions = readQuestions(item.arguments ?? {});
  const [values, setValues] = useState<Record<number, string>>({});
  const [sending, setSending] = useState(false);
  if (!questions) return null;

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
    }
  };

  return (
    <div className="approval-ask">
      {questions.map((question, index) => (
        <div className="approval-ask-item" key={question.question}>
          <Typography.Text strong>
            {question.header ? `${question.header} · ` : ""}
            {question.question}
          </Typography.Text>
          {question.options.length > 0 && (
            <Space wrap>
              {question.options.map((option) => (
                <Button
                  key={option.label}
                  size="small"
                  type={(values[index] ?? "").split(", ").includes(option.label) ? "primary" : "default"}
                  title={option.description}
                  onClick={() => pick(index, option, question.multi_select)}
                >
                  {option.label}
                </Button>
              ))}
            </Space>
          )}
          <Input
            value={values[index] ?? ""}
            placeholder={question.options.length > 0 ? t("也可以补充说明") : t("输入回答")}
            onChange={(event) => setValues((current) => ({...current, [index]: event.target.value}))}
          />
        </div>
      ))}
      <Button type="primary" disabled={busy || sending} onClick={() => void submit()}>
        {t("提交回答")}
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
                  loading={loading}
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
                      className="approval-card"
                      size="small"
                      style={{marginBottom: 12}}
                      title={<b>{item.tool_name}</b>}
                      extra={
                        <Typography.Text type="secondary">{time(item.created_at, language)}</Typography.Text>
                      }
                    >
                      <Space wrap style={{marginBottom: 8}}>
                        <Tag color="blue">
                          {t("第")} {item.current_step != null ? item.current_step + 1 : 1}/
                          {item.total_steps ?? 1} {t("步")}
                          {item.current_step_title ? ` · ${item.current_step_title}` : ""}
                        </Tag>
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
