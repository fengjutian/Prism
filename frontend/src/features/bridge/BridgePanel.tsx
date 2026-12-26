import {useCallback, useEffect, useMemo, useState} from "react";
import {
  App,
  Alert,
  Button,
  Card,
  Empty,
  FormItem,
  Input,
  Modal,
  Inline,
  Table,
  Tabs,
  Tag,
  Text,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api, ApiError} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {readQuestions} from "../approvals/questions";
import type {BridgeAgent, BridgeAgentGroup, BridgeApprovalGroup, BridgeConnection} from "../../types";
import "./bridge.css";

/** 聚合表的一行：远程 Agent + 它所在连接是否在线。 */
type BridgeAgentRow = BridgeAgent & {connected: boolean};

/**
 * 实例互联：把「另一台实例上的 Agent」接到本机来用。
 *
 * 两件事必须说清楚：
 *
 * 1. **配对密钥只写不读**——创建时提交一次，之后列表里永远不返回它；
 * 2. **浏览器不直连对端**——远程 Agent 的列表、消息、审批都从本机 API 转发，
 *    所以前端不需要知道对端地址，也不需要处理对端的证书/CORS。
 */
export function BridgePanel({canManage, onError}: {canManage: boolean; onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [items, setItems] = useState<BridgeConnection[]>([]);
  const [groups, setGroups] = useState<BridgeAgentGroup[]>([]);
  const [approvals, setApprovals] = useState<BridgeApprovalGroup[]>([]);
  const [loading, setLoading] = useState(true);
  const [disabledReason, setDisabledReason] = useState("");
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState("");
  const [keyword, setKeyword] = useState("");

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const [connections, remoteAgents, remoteApprovals] = await Promise.all([
        api.bridgeConnections(),
        api.bridgeAgents(),
        api.bridgeApprovals(),
      ]);
      setItems(connections);
      setGroups(remoteAgents);
      setApprovals(remoteApprovals);
      setDisabledReason("");
    } catch (error) {
      // 403 = 服务端关掉了 Bridge；404 = 后端还是旧版本、根本没挂这台路由。
      // 两者都属于「这页暂时用不了」，给页面内的说明，不要弹全局报错。
      if (error instanceof ApiError && (error.status === 403 || error.status === 404)) {
        setItems([]);
        setGroups([]);
        setApprovals([]);
        // 请求 id 适合排障日志，不适合放在页面提示里。
        const detail = error.message.replace(/\s*\(req_[^)]*\)\s*$/, "");
        setDisabledReason(
          error.status === 404
            ? t("服务端没有实例互联接口（404）。后端可能仍在运行旧版本，重启后端后再试。")
            : t("{0}。请确认服务端已设置 BRIDGE_ENABLED=true 并配置 SECRETS_KEY，然后重启。", detail),
        );
      } else {
        onError(error);
      }
    } finally {
      setLoading(false);
    }
  }, [onError, t]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function create() {
    if (!baseUrl.trim() || !apiKey.trim()) {
      message.error(t("对端地址与配对密钥都要填"));
      return;
    }
    setSaving(true);
    try {
      await api.createBridgeConnection({
        name: name.trim() || baseUrl.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
      });
      message.success(t("连接已建立"));
      setOpen(false);
      setName("");
      setBaseUrl("");
      setApiKey("");
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  async function test(item: BridgeConnection) {
    setBusyId(item.id);
    try {
      const result = await api.testBridgeConnection(item.id);
      if (result.ok) {
        message.success(t("对端可用，共 {0} 个 Agent", result.agents));
      } else {
        message.warning(result.detail || t("对端返回异常"));
      }
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setBusyId("");
    }
  }

  async function disconnect(item: BridgeConnection) {
    setBusyId(item.id);
    try {
      await api.deleteBridgeConnection(item.id);
      message.success(t("已断开"));
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setBusyId("");
    }
  }

  async function decide(
    group: BridgeApprovalGroup,
    approvalId: string,
    action: "approve" | "reject" | "answer",
    payload?: {reason?: string; answers?: {question: string; answer: string}[]},
  ) {
    setBusyId(approvalId);
    try {
      await api.decideBridgeApproval(group.connection_id, approvalId, action, payload);
      message.success(
        action === "approve"
          ? t("已批准（对端继续执行）")
          : action === "reject"
            ? t("已拒绝")
            : t("答案已提交"),
      );
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setBusyId("");
    }
  }

  const connections = useMemo(() => items.map((item) => ({...item, key: item.id})), [items]);

  const columns: TableColumnsType<BridgeConnection> = [
    {
      title: t("名称"),
      dataIndex: "name",
      width: 150,
      ellipsis: true,
      render: (value, record) => value || record.peer_base_url,
    },
    {title: t("对端"), dataIndex: "peer_base_url", width: 200, ellipsis: true},
    {
      title: t("状态"),
      dataIndex: "connected",
      width: 90,
      render: (_value, record) =>
        record.connected ? <Tag color="green">{t("已连接")}</Tag> : <Tag>{record.status}</Tag>,
    },
    {
      title: t("远程 Agent"),
      key: "agents",
      width: 100,
      align: "center",
      render: (_value, record) => {
        const group = groups.find((item) => item.connection_id === record.connection_id);
        return group ? t("{0} 个", group.agents.length) : "—";
      },
    },
    {
      title: t("待审批"),
      key: "approvals",
      width: 90,
      align: "center",
      render: (_value, record) => {
        const group = approvals.find((item) => item.connection_id === record.connection_id);
        return group && group.approvals.length > 0 ? <Tag color="orange">{group.approvals.length}</Tag> : "—";
      },
    },
    {
      title: t("操作"),
      key: "actions",
      width: 130,
      render: (_value, record) => (
        <Inline>
          <Button size="small" loading={busyId === record.id} onClick={() => void test(record)}>
            {t("测试")}
          </Button>
          <Button size="small" danger disabled={!canManage} onClick={() => void disconnect(record)}>
            {t("断开")}
          </Button>
        </Inline>
      ),
    },
  ];

  const pendingApprovals = approvals.flatMap((group) =>
    group.approvals.map((approval) => ({group, approval})),
  );

  // 聚合视图：所有连接的远程 Agent 汇成一张表，连接名作为一列；
  // 这也是「多连接」在本仓的口径——**只做展示聚合**，不做虚拟集群调度。
  const remoteAgents = groups.flatMap((group) =>
    group.agents.map((agent) => ({...agent, connected: group.connected})),
  );
  const filteredAgents = keyword.trim()
    ? remoteAgents.filter((agent) =>
        `${agent.name} ${agent.connection_name} ${agent.remote_id}`
          .toLowerCase()
          .includes(keyword.trim().toLowerCase()),
      )
    : remoteAgents;

  const remoteColumns: TableColumnsType<BridgeAgentRow> = [
    {title: t("连接"), dataIndex: "connection_name", width: 180, ellipsis: true},
    {
      title: t("Agent"),
      dataIndex: "name",
      ellipsis: true,
      render: (value, record) => value || record.remote_id,
    },
    {title: t("模型"), dataIndex: "model", width: 220, ellipsis: true},
    {
      title: t("状态"),
      dataIndex: "connected",
      width: 100,
      render: (value: boolean) => (value ? <Tag color="green">{t("在线")}</Tag> : <Tag>{t("未连接")}</Tag>),
    },
  ];

  return (
    <div className="workspace-page bridge-page" aria-busy={loading || undefined}>
      <div className="bridge-sections">
        {disabledReason ? (
          <Alert type="info" showIcon message={t("实例互联暂不可用")} description={disabledReason} />
        ) : null}

        <Tabs
          className="workspace-tabs bridge-tabs"
          lazy
          items={[
            {
              key: "connections",
              label: t("连接"),
              children: (
                <section className="bridge-tab-panel" aria-label={t("连接")}>
                  <div className="bridge-tab-toolbar">
                    <Button
                      type="primary"
                      disabled={!canManage || Boolean(disabledReason)}
                      onClick={() => setOpen(true)}
                    >
                      {t("新建连接")}
                    </Button>
                  </div>
                  <Table
                    rowKey="id"
                    size="small"
                    loading={loading}
                    columns={columns}
                    dataSource={connections}
                    pagination={false}
                    scroll={{x: 760}}
                    locale={{
                      emptyText: (
                        <Empty
                          description={t("还没有连接。新建一条，填入对端地址与对端管理员签发的 API Key。")}
                        />
                      ),
                    }}
                  />
                </section>
              ),
            },
            {
              key: "agents",
              label: t("远程 Agent ({0})", remoteAgents.length),
              children: (
                <section className="bridge-tab-panel" aria-label={t("远程 Agent")}>
                  <div className="bridge-tab-toolbar bridge-agent-tools">
                    <Text type="secondary" className="bridge-agent-count">
                      {t(
                        "共 {0} 个 / {1} 条连接",
                        remoteAgents.length,
                        groups.filter((group) => group.connected).length,
                      )}
                    </Text>
                    <Input
                      allowClear
                      placeholder={t("搜索 Agent 或连接")}
                      value={keyword}
                      onChange={(event) => setKeyword(event.target.value)}
                      className="bridge-agent-search"
                    />
                  </div>
                  <Table
                    rowKey="id"
                    size="small"
                    loading={loading}
                    columns={remoteColumns}
                    dataSource={filteredAgents}
                    pagination={false}
                    scroll={{x: 760}}
                    locale={{
                      emptyText: (
                        <Empty
                          description={t(
                            "连接建立后，对端的 Agent 会出现在这里（发起侧只读，不可编辑/删除）",
                          )}
                        />
                      ),
                    }}
                  />
                </section>
              ),
            },
            ...(!disabledReason
              ? [
                  {
                    key: "approvals",
                    label: t("远程待审批 ({0})", pendingApprovals.length),
                    children: (
                      <RemoteApprovalList
                        pendingApprovals={pendingApprovals}
                        canManage={canManage}
                        busyId={busyId}
                        onDecide={decide}
                      />
                    ),
                  },
                ]
              : []),
          ]}
        />

        <Modal
          open={open}
          title={t("新建连接")}
          okText={t("建立")}
          confirmLoading={saving}
          onCancel={() => setOpen(false)}
          onOk={() => void create()}
        >
          <Inline direction="vertical" style={{width: "100%"}} size="middle">
            <FormItem label={t("名称")}>
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder={t("例如：总部实例")}
              />
            </FormItem>
            <FormItem
              label={t("对端地址")}
              extra={t("必须是 https://；内网测试可显式设置 BRIDGE_ALLOW_INSECURE=true")}
            >
              <Input
                value={baseUrl}
                onChange={(event) => setBaseUrl(event.target.value)}
                placeholder="https://peer.example.com"
              />
            </FormItem>
            <FormItem
              label={t("配对密钥")}
              extra={t("对端管理员签发的一把 API Key（需要 admin 角色）。只在建连时提交一次。")}
            >
              <Input
                value={apiKey}
                type="password"
                onChange={(event) => setApiKey(event.target.value)}
                placeholder="oak_..."
              />
            </FormItem>
          </Inline>
        </Modal>
      </div>
    </div>
  );
}

const ASK_USER_TOOL = "ask_user_question";

type PendingApproval = {group: BridgeApprovalGroup; approval: Record<string, unknown>};

/** 远程待审批：普通审批直接批/拒；`ask_user_question` 先填答案再提交。 */
function RemoteApprovalList({
  pendingApprovals,
  canManage,
  busyId,
  onDecide,
}: {
  pendingApprovals: PendingApproval[];
  canManage: boolean;
  busyId: string;
  onDecide: (
    group: BridgeApprovalGroup,
    approvalId: string,
    action: "approve" | "reject" | "answer",
    payload?: {answers?: {question: string; answer: string}[]},
  ) => Promise<void>;
}) {
  const {t} = usePreferences();
  return (
    <section className="bridge-tab-panel bridge-approval-panel" aria-label={t("远程待审批")}>
      {pendingApprovals.length === 0 ? (
        <Empty description={t("对端没有等你批的审批")} />
      ) : (
        <Inline direction="vertical" style={{width: "100%"}} size="small">
          {pendingApprovals.map(({group, approval}) => (
            <RemoteApprovalItem
              key={`${group.connection_id}-${String(approval.id ?? "")}`}
              group={group}
              approval={approval}
              canManage={canManage}
              busyId={busyId}
              onDecide={onDecide}
            />
          ))}
        </Inline>
      )}
    </section>
  );
}

function RemoteApprovalItem({
  group,
  approval,
  canManage,
  busyId,
  onDecide,
}: {
  group: BridgeApprovalGroup;
  approval: Record<string, unknown>;
  canManage: boolean;
  busyId: string;
  onDecide: (
    group: BridgeApprovalGroup,
    approvalId: string,
    action: "approve" | "reject" | "answer",
    payload?: {answers?: {question: string; answer: string}[]},
  ) => Promise<void>;
}) {
  const {t} = usePreferences();
  const id = String(approval.id ?? "");
  const tool = String(approval.tool_name ?? approval.tool ?? t("工具调用"));
  const questions = useMemo(
    () =>
      tool === ASK_USER_TOOL ? readQuestions((approval.arguments ?? {}) as Record<string, unknown>) : null,
    [tool, approval.arguments],
  );
  const [values, setValues] = useState<Record<number, string>>({});
  const busy = busyId === id;

  function submitAnswers(list: {question: string; answer: string}[]) {
    return onDecide(group, id, "answer", {answers: list});
  }

  return (
    <Card
      size="small"
      title={
        <Inline size={6}>
          <Tag color="blue">{group.connection_name}</Tag>
          {tool}
        </Inline>
      }
    >
      {questions ? (
        <Inline direction="vertical" style={{width: "100%"}} size="small">
          {questions.map((question, index) => (
            <div key={question.question}>
              <Text strong>
                {question.header ? `${question.header} · ` : ""}
                {question.question}
              </Text>
              <Inline wrap>
                {question.options.map((option) => (
                  <Button
                    key={option.label}
                    size="small"
                    type={(values[index] ?? "").split(", ").includes(option.label) ? "primary" : "default"}
                    onClick={() =>
                      setValues((current) => {
                        if (!question.multi_select) return {...current, [index]: option.label};
                        const picked = (current[index] ?? "").split(", ").filter(Boolean);
                        const next = picked.includes(option.label)
                          ? picked.filter((value) => value !== option.label)
                          : [...picked, option.label];
                        return {...current, [index]: next.join(", ")};
                      })
                    }
                  >
                    {option.label}
                  </Button>
                ))}
              </Inline>
              <Input
                value={values[index] ?? ""}
                placeholder={question.options.length > 0 ? t("也可以补充说明") : t("输入回答")}
                onChange={(event) => setValues((current) => ({...current, [index]: event.target.value}))}
              />
            </div>
          ))}
          <Button
            type="primary"
            loading={busy}
            disabled={!canManage}
            onClick={() =>
              void submitAnswers(
                questions.map((question, index) => ({
                  question: question.question,
                  answer: values[index] ?? "",
                })),
              )
            }
          >
            {t("提交回答")}
          </Button>
        </Inline>
      ) : (
        <Inline>
          <Text type="secondary">{id}</Text>
          <Button
            size="small"
            type="primary"
            loading={busy}
            disabled={!canManage}
            onClick={() => void onDecide(group, id, "approve")}
          >
            {t("批准")}
          </Button>
          <Button
            size="small"
            danger
            loading={busy}
            disabled={!canManage}
            onClick={() => void onDecide(group, id, "reject")}
          >
            {t("拒绝")}
          </Button>
        </Inline>
      )}
    </Card>
  );
}
