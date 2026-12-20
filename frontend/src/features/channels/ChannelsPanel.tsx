import {useCallback, useEffect, useMemo, useState} from "react";
import {
  CopyButton,
  Alert,
  App,
  Button,
  Card,
  Empty,
  FormItem,
  Input,
  Modal,
  Popconfirm,
  Select,
  Inline,
  Switch,
  Table,
  Tag,
  Text,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import {serverOrigin} from "../../client/config";
import type {
  Agent,
  BotCreatorProvider,
  BotCreatorSession,
  Channel,
  ChannelKind,
} from "../../types";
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
  const [creatorOpen, setCreatorOpen] = useState(false);
  const [creatorProviders, setCreatorProviders] = useState<BotCreatorProvider[]>([]);
  const [creatorSession, setCreatorSession] = useState<BotCreatorSession | null>(null);
  const [creatorName, setCreatorName] = useState("");
  const [creatorForm, setCreatorForm] = useState({
    app_id: "",
    app_secret: "",
    encrypt_key: "",
    verification_token: "",
  });
  const [creatorLoading, setCreatorLoading] = useState(false);
  const [creatorError, setCreatorError] = useState("");
  const [creatorQr, setCreatorQr] = useState("");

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

  useEffect(() => {
    if (
      !creatorOpen ||
      !creatorSession ||
      !["starting", "waiting_scan"].includes(creatorSession.status)
    ) {
      return;
    }
    const timer = window.setInterval(() => {
      api
        .botCreatorSession(agentId, creatorSession.id)
        .then((next) => {
          setCreatorSession(next);
          if (next.app_id) {
            setCreatorForm((prev) => ({...prev, app_id: next.app_id}));
          }
        })
        .catch(() => undefined);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [agentId, creatorOpen, creatorSession, creatorSession?.status]);

  useEffect(() => {
    let cancelled = false;
    let objectUrl = "";
    if (!creatorOpen || !creatorSession?.qr_url) {
      setCreatorQr("");
      return;
    }
    setCreatorQr("");
    api
      .botCreatorQr(agentId, creatorSession.id)
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setCreatorQr(objectUrl);
      })
      .catch(() => {
        if (!cancelled) setCreatorQr("");
      });
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [agentId, creatorOpen, creatorSession?.id, creatorSession?.qr_url]);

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

  function openCreator() {
    setCreatorOpen(true);
    setCreatorProviders([]);
    setCreatorSession(null);
    setCreatorName("");
    setCreatorForm({app_id: "", app_secret: "", encrypt_key: "", verification_token: ""});
    setCreatorError("");
    if (!agentId) return;
    api
      .botCreators(agentId)
      .then(setCreatorProviders)
      .catch((error: unknown) => {
        setCreatorError(error instanceof Error ? error.message : String(error));
      });
  }

  async function startCreator() {
    if (!agentId) return;
    setCreatorLoading(true);
    setCreatorError("");
    try {
      const session = await api.startBotCreatorSession(
        agentId,
        creatorProviders[0]?.platform ?? "feishu",
      );
      setCreatorSession(session);
      if (session.app_id) setCreatorForm((prev) => ({...prev, app_id: session.app_id}));
    } catch (error) {
      setCreatorError(error instanceof Error ? error.message : String(error));
    } finally {
      setCreatorLoading(false);
    }
  }

  async function completeCreator() {
    if (!creatorSession) return;
    if (!creatorName.trim()) {
      setCreatorError(t("请填写渠道名称"));
      return;
    }
    setCreatorLoading(true);
    setCreatorError("");
    try {
      await api.completeBotCreatorSession(agentId, creatorSession.id, {
        name: creatorName.trim(),
        enabled: true,
        encrypt_key: creatorForm.encrypt_key,
        verification_token: creatorForm.verification_token,
        app_id: creatorForm.app_id,
        app_secret: creatorForm.app_secret,
      });
      message.success(t("机器人已创建。"));
      setCreatorOpen(false);
      await reload();
    } catch (error) {
      setCreatorError(error instanceof Error ? error.message : String(error));
    } finally {
      setCreatorLoading(false);
    }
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

  const columns: TableColumnsType<Channel> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string) => <Text strong>{value}</Text>,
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
        <Inline>
          <Text code>{value}</Text>
          <CopyButton
            value={`${serverOrigin()}${record.webhook_path}`}
            label={t("复制")}
            size="small"
            onCopied={() => message.success(t("回调地址已复制。"))}
            onError={() => message.info(`${serverOrigin()}${record.webhook_path}`)}
          />
        </Inline>
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 280,
      render: (_value: unknown, record: Channel) =>
        canManage ? (
          <Inline>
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
          </Inline>
        ) : (
          <Text type="secondary">{t("只读")}</Text>
        ),
    },
  ];

  return (
    <div className="workspace-page channels-page">
      <Card
        size="small"
        title={t("渠道（钉钉 / 企业微信 / 微信公众号）")}
        extra={
          <Inline>
            <Select
              value={agentId}
              onChange={(value) => setAgentId(String(value))}
              options={agentOptions}
              placeholder={t("选择 Agent")}
              style={{width: 200}}
            />
            {canManage ? (
              <>
                <Button onClick={openCreator}>{t("机器人创建器")}</Button>
                <Button type="primary" onClick={openCreate}>
                  {t("新建渠道")}
                </Button>
              </>
            ) : (
              <Tag>{t("只读")}</Tag>
            )}
          </Inline>
        }
      >
        <Inline direction="vertical" size="middle" align="stretch" style={{width: "100%"}}>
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

          <Text type="secondary">
            {t(
              "配置完把「回调地址」填到平台后台。钉钉填机器人回调；企业微信/公众号填接收消息服务器 URL，并保证 Token 与 EncodingAESKey 一致。",
            )}
          </Text>
        </Inline>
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
          <FormItem label={t("渠道名称")}>
            <Input
              maxLength={120}
              value={name}
              placeholder={t("例如：客服钉钉机器人")}
              onChange={(event) => setName(event.target.value)}
            />
          </FormItem>
          <FormItem label={t("渠道类型")}>
            <Select
              value={kind}
              disabled={!!editing}
              options={kindOptions}
              onChange={(value) => resetForm(String(value))}
            />
          </FormItem>
          {activeKind?.description && <Text type="secondary">{activeKind.description}</Text>}
          {activeKind?.fields.map((field) => {
            const configured = !!editing?.secrets_set.includes(field.name);
            return (
              <FormItem
                key={field.name}
                label={field.label}
                extra={
                  field.kind === "password" && configured
                    ? t("已配置；留空表示保持原值。")
                    : field.help || undefined
                }
                error={formError?.includes(field.label) ? formError : undefined}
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
              </FormItem>
            );
          })}
          {formError && !activeKind?.fields.some((field) => formError.includes(field.label)) && (
            <div className="ui-field-error" role="alert">
              {formError}
            </div>
          )}
          <Inline>
            <Button onClick={() => void probeDraft()} loading={probing}>
              {t("检查连接")}
            </Button>
            {probeResult && <Tag color={probeResult.ok ? "green" : "red"}>{probeResult.detail}</Tag>}
          </Inline>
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
          <FormItem
            label={t("外部用户 ID")}
            extra={t("钉钉填 staffId，企业微信填 UserID，公众号填 OpenID。")}
          >
            <Input
              value={pushUserId}
              placeholder="staff-001"
              onChange={(event) => setPushUserId(event.target.value)}
            />
          </FormItem>
          <FormItem
            label={t("消息内容")}
            extra={t("直接发给平台，不创建会话、不运行模型；公众号受 48 小时交互窗口限制。")}
          >
            <Input.TextArea
              rows={4}
              maxLength={30000}
              value={pushText}
              onChange={(event) => setPushText(event.target.value)}
            />
          </FormItem>
        </div>
      </Modal>

      <Modal
        title={t("机器人创建器")}
        open={creatorOpen}
        onCancel={() => setCreatorOpen(false)}
        onOk={() => void (creatorSession ? completeCreator() : startCreator())}
        confirmLoading={creatorLoading}
        okText={creatorSession ? t("完成创建") : t("开始创建")}
        cancelText={t("取消")}
      >
        <div className="ui-dialog-form">
          {creatorError && <Alert type="error" showIcon message={creatorError} />}
          {!creatorSession && (
            <>
              <Text type="secondary">
                {t("先创建机器人会话；扫码创建需要可选的 lark-oapi，未安装时可手动填写凭据。")}
              </Text>
              {(creatorProviders[0]?.steps ?? []).map((step, index) => (
                <Text key={step}>{`${index + 1}. ${step}`}</Text>
              ))}
              {creatorProviders[0]?.setup_url && (
                <Inline>
                  <Text code>{creatorProviders[0].setup_url}</Text>
                  <CopyButton
                    value={creatorProviders[0].setup_url}
                    label={t("复制")}
                    size="small"
                  />
                </Inline>
              )}
            </>
          )}
          {creatorSession && (
            <>
              <Inline>
                <Text>{t("创建状态")}</Text>
                <Tag
                  color={
                    ["created", "completed"].includes(creatorSession.status)
                      ? "green"
                      : creatorSession.status === "failed"
                        ? "red"
                        : creatorSession.status === "manual_required"
                          ? "blue"
                          : "processing"
                  }
                >
                  {creatorSession.status}
                </Tag>
              </Inline>
              {creatorSession.error && (
                <Alert type="error" showIcon message={creatorSession.error} />
              )}
              {creatorSession.qr_url && (
                <Inline>
                  <Button
                    onClick={() =>
                      window.open(creatorSession.qr_url, "_blank", "noopener,noreferrer")
                    }
                  >
                    {t("打开授权链接")}
                  </Button>
                  <CopyButton value={creatorSession.qr_url} label={t("复制")} size="small" />
                </Inline>
              )}
              {creatorQr && (
                <img
                  src={creatorQr}
                  alt={t("机器人创建二维码")}
                  style={{width: 220, height: 220, display: "block", margin: "8px 0"}}
                />
              )}
              {(creatorSession.steps ?? []).map((step, index) => (
                <Text key={step}>{`${index + 1}. ${step}`}</Text>
              ))}
              <FormItem label={t("渠道名称")}>
                <Input
                  maxLength={120}
                  value={creatorName}
                  placeholder={t("例如：客服飞书机器人")}
                  onChange={(event) => setCreatorName(event.target.value)}
                />
              </FormItem>
              <FormItem label="App ID">
                <Input
                  value={creatorForm.app_id}
                  placeholder={creatorSession.app_id || "cli_..."}
                  onChange={(event) =>
                    setCreatorForm((prev) => ({...prev, app_id: event.target.value}))
                  }
                />
              </FormItem>
              <FormItem
                label="App Secret"
                extra={
                  creatorSession.has_app_secret
                    ? t("扫码创建已提供，可留空")
                    : t("飞书开放平台里的 App Secret")
                }
              >
                <Input
                  type="password"
                  value={creatorForm.app_secret}
                  onChange={(event) =>
                    setCreatorForm((prev) => ({...prev, app_secret: event.target.value}))
                  }
                />
              </FormItem>
              <FormItem label="Encrypt Key">
                <Input
                  value={creatorForm.encrypt_key}
                  onChange={(event) =>
                    setCreatorForm((prev) => ({...prev, encrypt_key: event.target.value}))
                  }
                />
              </FormItem>
              <FormItem label="Verification Token">
                <Input
                  value={creatorForm.verification_token}
                  onChange={(event) =>
                    setCreatorForm((prev) => ({
                      ...prev,
                      verification_token: event.target.value,
                    }))
                  }
                />
              </FormItem>
            </>
          )}
        </div>
      </Modal>
    </div>
  );
}
