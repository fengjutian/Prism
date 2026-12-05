import {useCallback, useEffect, useMemo, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Field,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {api} from "../../api";
import {serverOrigin} from "../../client/config";
import type {Agent, Channel, ChannelKind} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/**
 * 多渠道网关：一个 Agent 可以接钉钉 / 企业微信 / 微信公众号。
 *
 * 配置里的密码字段**只写不读**：编辑时留空表示保持原值；右下角的回调地址
 * 直接复制到对应平台的后台即可。真正的消息处理在服务端后台任务里完成。
 */
export function ChannelsPanel({
  agents,
  canManage,
  onError,
}: {
  agents: Agent[];
  canManage: boolean;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [kinds, setKinds] = useState<ChannelKind[]>([]);
  const [agentId, setAgentId] = useState(agents[0]?.id ?? "");
  const [items, setItems] = useState<Channel[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Channel | null>(null);
  const [kind, setKind] = useState("dingtalk");
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);
  const [probingId, setProbingId] = useState("");
  const [probeResult, setProbeResult] = useState<{ok: boolean; detail: string; latency_ms: number} | null>(
    null,
  );
  const [formError, setFormError] = useState("");
  const [pushTarget, setPushTarget] = useState<Channel | null>(null);
  const [pushUserId, setPushUserId] = useState("");
  const [pushText, setPushText] = useState("");
  const [pushing, setPushing] = useState(false);

  useEffect(() => {
    api.channelKinds().then(setKinds).catch(onError);
  }, [onError]);

  useEffect(() => {
    if (agents.length === 0) {
      setAgentId("");
      return;
    }
    if (!agents.some((agent) => agent.id === agentId)) setAgentId(agents[0].id);
  }, [agents, agentId]);

  const reload = useCallback(async () => {
    if (!agentId) {
      setItems([]);
      return;
    }
    setLoading(true);
    try {
      setItems(await api.channels(agentId));
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [agentId, onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const activeKind = useMemo(() => kinds.find((item) => item.kind === kind), [kinds, kind]);
  const agentOptions = useMemo(() => agents.map((agent) => ({value: agent.id, label: agent.name})), [agents]);
  const kindOptions = useMemo(() => kinds.map((item) => ({value: item.kind, label: item.label})), [kinds]);
  const kindLabel = (value: string) => kinds.find((item) => item.kind === value)?.label ?? value;

  function resetForm(nextKind = "dingtalk") {
    setEditing(null);
    setKind(nextKind);
    setName("");
    setValues({});
    setProbeResult(null);
    setFormError("");
  }

  function openCreate() {
    resetForm(kinds[0]?.kind ?? "dingtalk");
    setOpen(true);
  }

  function openEdit(channel: Channel) {
    setEditing(channel);
    setKind(channel.kind);
    setName(channel.name);
    const next: Record<string, string> = {};
    for (const [key, value] of Object.entries(channel.config)) next[key] = String(value ?? "");
    setValues(next);
    setFormError("");
    setOpen(true);
  }

  /** 把表单拼成后端配置；校验失败返回 null 并显示错误。 */
  function buildConfig(): Record<string, unknown> | null {
    if (!activeKind) return null;
    if (!name.trim()) {
      setFormError(t("请填写渠道名称"));
      return null;
    }
    const config: Record<string, unknown> = {};
    for (const field of activeKind.fields) {
      const raw = (values[field.name] ?? "").trim();
      const keepsSecret =
        !!editing && field.kind === "password" && editing.secrets_set.includes(field.name) && !raw;
      if (!raw && field.required && !keepsSecret) {
        setFormError(t("请填写 {0}", field.label));
        return null;
      }
      // 编辑时密码留空 = 保持原值：不把空串发给后端。
      if (field.kind === "password" && editing && !raw) continue;
      if (raw) config[field.name] = raw;
      else if (!field.required) config[field.name] = "";
    }
    setFormError("");
    return config;
  }

  async function save() {
    const config = buildConfig();
    if (!config) return;
    setSaving(true);
    try {
      if (editing) {
        await api.updateChannel(agentId, editing.id, {name: name.trim(), config});
        message.success(t("渠道已更新。"));
      } else {
        await api.createChannel(agentId, {kind, name: name.trim(), config});
        message.success(t("渠道已创建。"));
      }
      setOpen(false);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  /** 保存前检查：用草稿配置换一次平台 token，不落库。 */
  async function probeDraft() {
    const config = buildConfig();
    if (!config) return;
    setProbing(true);
    setProbeResult(null);
    try {
      const result = await api.probeChannelConfig(agentId, {
        kind,
        config,
        ...(editing ? {channel_id: editing.id} : {}),
      });
      setProbeResult(result);
      if (result.ok) message.success(result.detail);
      else message.error(result.detail);
    } catch (error) {
      onError(error);
    } finally {
      setProbing(false);
    }
  }

  async function checkSaved(channel: Channel) {
    setProbingId(channel.id);
    try {
      const result = await api.probeChannel(agentId, channel.id);
      if (result.ok) message.success(`${channel.name}：${result.detail}`);
      else message.error(`${channel.name}：${result.detail}`);
    } catch (error) {
      onError(error);
    } finally {
      setProbingId("");
    }
  }

  async function sendPush() {
    if (!pushTarget) return;
    if (!pushUserId.trim() || !pushText.trim()) {
      message.error(t("请填写外部用户 ID 与消息内容"));
      return;
    }
    setPushing(true);
    try {
      await api.pushChannel(agentId, pushTarget.id, {
        external_user_id: pushUserId.trim(),
        text: pushText.trim(),
      });
      message.success(t("已推送到平台。"));
      setPushTarget(null);
    } catch (error) {
      onError(error);
    } finally {
      setPushing(false);
    }
  }

  async function toggle(channel: Channel, enabled: boolean) {
    try {
      await api.updateChannel(agentId, channel.id, {enabled});
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  async function remove(channel: Channel) {
    try {
      await api.deleteChannel(agentId, channel.id);
      message.success(t("已删除 {0}。", channel.name));
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  async function copyWebhook(channel: Channel) {
    const url = `${serverOrigin()}${channel.webhook_path}`;
    try {
      await navigator.clipboard.writeText(url);
      message.success(t("回调地址已复制。"));
    } catch {
      message.info(url);
    }
  }

  const columns: TableColumnsType<Channel> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string) => <Typography.Text strong>{value}</Typography.Text>,
    },
    {
      title: t("类型"),
      dataIndex: "kind",
      key: "kind",
      width: 120,
      render: (value: string) => <Tag color="blue">{kindLabel(value)}</Tag>,
    },
    {
      title: t("启用"),
      dataIndex: "enabled",
      key: "enabled",
      width: 90,
      render: (value: boolean, record: Channel) => (
        <Switch checked={value} disabled={!canManage} onChange={(checked) => void toggle(record, checked)} />
      ),
    },
    {
      title: t("回调地址"),
      dataIndex: "webhook_path",
      key: "webhook_path",
      render: (value: string, record: Channel) => (
        <Space>
          <Typography.Text code>{value}</Typography.Text>
          <Button size="small" onClick={() => void copyWebhook(record)}>
            {t("复制")}
          </Button>
        </Space>
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 280,
      render: (_value: unknown, record: Channel) =>
        canManage ? (
          <Space>
            <Button size="small" loading={probingId === record.id} onClick={() => void checkSaved(record)}>
              {t("检查")}
            </Button>
            <Button size="small" onClick={() => setPushTarget(record)}>
              {t("推送")}
            </Button>
            <Button size="small" onClick={() => openEdit(record)}>
              {t("编辑")}
            </Button>
            <Popconfirm
              title={t("删除这个渠道？")}
              description={t("平台回调会立即失效；已有的会话绑定保留。")}
              okText={t("删除")}
              cancelText={t("取消")}
              onConfirm={() => void remove(record)}
            >
              <Button size="small" danger>
                {t("删除")}
              </Button>
            </Popconfirm>
          </Space>
        ) : (
          <Typography.Text type="secondary">{t("只读")}</Typography.Text>
        ),
    },
  ];

  return (
    <div className="workspace-page channels-page">
      <Card
        size="small"
        title={t("渠道（钉钉 / 企业微信 / 微信公众号）")}
        extra={
          <Space>
            <Select
              value={agentId}
              onChange={(value) => setAgentId(String(value))}
              options={agentOptions}
              placeholder={t("选择 Agent")}
              style={{minWidth: 180}}
            />
            {canManage ? (
              <Button type="primary" onClick={openCreate}>
                {t("新建渠道")}
              </Button>
            ) : (
              <Tag>{t("只读")}</Tag>
            )}
          </Space>
        }
      >
        <Space direction="vertical" size="middle" align="stretch" style={{width: "100%"}}>
          <Alert
            type="info"
            showIcon
            message={t("回复走主动推送，回调只负责收消息")}
            description={t(
              "平台回调会先收到 200，再由后台任务跑 Agent 并用平台接口把回复发出去；同一事件按平台消息 id 去重。凭据用 SECRETS_KEY 加密存储，读接口只返回非敏感字段。",
            )}
          />

          <Table<Channel>
            rowKey="id"
            size="small"
            loading={loading}
            columns={columns}
            dataSource={items}
            pagination={false}
            locale={{
              emptyText: (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={t("还没有渠道。先选择一个 Agent，再新建钉钉或微信渠道。")}
                />
              ),
            }}
          />

          <Typography.Text type="secondary">
            {t(
              "配置完把「回调地址」填到平台后台。钉钉填机器人回调；企业微信/公众号填接收消息服务器 URL，并保证 Token 与 EncodingAESKey 一致。",
            )}
          </Typography.Text>
        </Space>
      </Card>

      <Modal
        title={editing ? t("编辑渠道") : t("新建渠道")}
        open={open}
        onCancel={() => setOpen(false)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText={t("保存")}
        cancelText={t("取消")}
      >
        <div className="ui-dialog-form">
          <Field label={t("渠道名称")}>
            <Input
              maxLength={120}
              value={name}
              placeholder={t("例如：客服钉钉机器人")}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field label={t("渠道类型")}>
            <Select
              value={kind}
              disabled={!!editing}
              options={kindOptions}
              onChange={(value) => resetForm(String(value))}
            />
          </Field>
          {activeKind?.description && (
            <Typography.Text type="secondary">{activeKind.description}</Typography.Text>
          )}
          {activeKind?.fields.map((field) => {
            const configured = !!editing?.secrets_set.includes(field.name);
            return (
              <Field
                key={field.name}
                label={field.label}
                extra={
                  field.kind === "password" && configured
                    ? t("已配置；留空表示保持原值。")
                    : field.help || undefined
                }
                error={formError && formError.includes(field.label) ? formError : undefined}
              >
                {field.kind === "password" ? (
                  <Input.Password
                    autoComplete="new-password"
                    placeholder={configured ? "••••••••" : field.placeholder}
                    value={values[field.name] ?? ""}
                    onChange={(event) => setValues((prev) => ({...prev, [field.name]: event.target.value}))}
                  />
                ) : (
                  <Input
                    placeholder={field.placeholder}
                    value={values[field.name] ?? ""}
                    onChange={(event) => setValues((prev) => ({...prev, [field.name]: event.target.value}))}
                  />
                )}
              </Field>
            );
          })}
          {formError && !activeKind?.fields.some((field) => formError.includes(field.label)) && (
            <div className="ui-field-error" role="alert">
              {formError}
            </div>
          )}
          <Space>
            <Button onClick={() => void probeDraft()} loading={probing}>
              {t("检查连接")}
            </Button>
            {probeResult && <Tag color={probeResult.ok ? "green" : "red"}>{probeResult.detail}</Tag>}
          </Space>
        </div>
      </Modal>

      <Modal
        title={`${t("主动推送")}${pushTarget ? ` · ${pushTarget.name}` : ""}`}
        open={!!pushTarget}
        onCancel={() => setPushTarget(null)}
        onOk={() => void sendPush()}
        confirmLoading={pushing}
        okText={t("推送")}
        cancelText={t("取消")}
      >
        <div className="ui-dialog-form">
          <Field label={t("外部用户 ID")} extra={t("钉钉填 staffId，企业微信填 UserID，公众号填 OpenID。")}>
            <Input
              value={pushUserId}
              placeholder="staff-001"
              onChange={(event) => setPushUserId(event.target.value)}
            />
          </Field>
          <Field
            label={t("消息内容")}
            extra={t("直接发给平台，不创建会话、不运行模型；公众号受 48 小时交互窗口限制。")}
          >
            <Input.TextArea
              rows={4}
              maxLength={30000}
              value={pushText}
              onChange={(event) => setPushText(event.target.value)}
            />
          </Field>
        </div>
      </Modal>
    </div>
  );
}
