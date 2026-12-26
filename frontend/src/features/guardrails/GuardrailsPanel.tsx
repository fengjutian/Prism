import type {TagColor} from "@prism/ui";
import {useCallback, useEffect, useRef, useState} from "react";
import {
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
  Tabs,
  Tag,
  Text,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import {request} from "../../client/transport";
import type {GuardrailEvent, GuardrailPolicy} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

import {DIRECTION_LABEL, SecurityOverview} from "./SecurityOverview";
import {TaskScopePanel} from "./TaskScopePanel";
import {SimulationPanel} from "./SimulationPanel";

const SAMPLE_RULES = JSON.stringify([{name: "手机号", pattern: "(?<!\\d)1[3-9]\\d{9}(?!\\d)"}], null, 2);

const ACTION_LABEL: Record<string, string> = {block: "拦截", redact: "脱敏", log: "只记录"};
function actionColor(action: string): TagColor {
  return action === "block" ? "error" : action === "redact" ? "warning" : "default";
}

/**
 * Prompt 防火墙：策略与命中事件。
 *
 * 事件表只展示规则名、方向、动作与内容长度；**没有原文**，因为后端不存。
 * 规则是正则数组，保存前由后端编译校验（非法正则会 422）。
 */
export function GuardrailsPanel({
  canManage,
  canScope = false,
  onError,
}: {
  canManage: boolean;
  canScope?: boolean;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [policies, setPolicies] = useState<GuardrailPolicy[]>([]);
  const [events, setEvents] = useState<GuardrailEvent[]>([]);
  const [activeTab, setActiveTab] = useState("overview");
  const [loading, setLoading] = useState(true);
  const [eventSource, setEventSource] = useState("");
  const [semanticOnly, setSemanticOnly] = useState(false);
  const eventRequest = useRef(0);
  const [eventsLoading, setEventsLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<GuardrailPolicy | null>(null);
  const [name, setName] = useState("");
  const [direction, setDirection] = useState("input");
  const [action, setAction] = useState("block");
  const [enabled, setEnabled] = useState(true);
  const [rulesText, setRulesText] = useState(SAMPLE_RULES);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState("");

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setPolicies(await api.guardrailPolicies());
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  const reloadEvents = useCallback(async () => {
    const id = ++eventRequest.current;
    setEventsLoading(true);
    setEvents([]);
    try {
      const page = semanticOnly
        ? await request<{items: GuardrailEvent[]}>(
            `/guardrails/events?limit=100&semantic_only=true&direction=${encodeURIComponent(eventSource)}`,
          )
        : await api.guardrailEvents(100, eventSource || undefined);
      if (id === eventRequest.current) setEvents(page.items);
    } catch (error) {
      if (id === eventRequest.current) onError(error);
    } finally {
      if (id === eventRequest.current) setEventsLoading(false);
    }
  }, [onError, eventSource, semanticOnly]);

  useEffect(() => {
    void reload();
  }, [reload]);
  useEffect(() => {
    if (activeTab === "events") void reloadEvents();
    return () => {
      eventRequest.current++;
    };
  }, [activeTab, reloadEvents]);

  function startCreate() {
    setEditing(null);
    setName("");
    setDirection("input");
    setAction("block");
    setEnabled(true);
    setRulesText(SAMPLE_RULES);
    setFormError("");
    setOpen(true);
  }

  function startEdit(policy: GuardrailPolicy) {
    setEditing(policy);
    setName(policy.name);
    setDirection(policy.direction);
    setAction(policy.action);
    setEnabled(policy.enabled);
    setRulesText(JSON.stringify(policy.rules, null, 2));
    setFormError("");
    setOpen(true);
  }

  async function fillPreset(kind: "pii" | "secrets" | "prompt_injection") {
    try {
      const result = await api.guardrailPresets();
      setRulesText(JSON.stringify(result.presets[kind] ?? [], null, 2));
    } catch (error) {
      onError(error);
    }
  }

  async function save() {
    let rules: unknown;
    try {
      rules = JSON.parse(rulesText);
    } catch {
      setFormError(t("规则不是合法 JSON。"));
      return;
    }
    if (!Array.isArray(rules) || rules.length === 0) {
      setFormError(t("规则必须是非空数组。"));
      return;
    }
    if (!name.trim()) {
      setFormError(t("请填写策略名称。"));
      return;
    }
    setFormError("");
    setSaving(true);
    try {
      if (editing) {
        await api.updateGuardrailPolicy(editing.id, {
          name: name.trim(),
          direction,
          action,
          rules,
          enabled,
        });
        message.success(t("策略已更新。"));
      } else {
        await api.createGuardrailPolicy({
          name: name.trim(),
          direction,
          action,
          rules,
          enabled,
        });
        message.success(t("策略已创建。"));
      }
      setOpen(false);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  async function toggle(policy: GuardrailPolicy, checked: boolean) {
    try {
      await api.updateGuardrailPolicy(policy.id, {enabled: checked});
      setPolicies((items) =>
        items.map((item) => (item.id === policy.id ? {...item, enabled: checked} : item)),
      );
    } catch (error) {
      onError(error);
    }
  }

  async function remove(policy: GuardrailPolicy) {
    try {
      await api.deleteGuardrailPolicy(policy.id);
      message.success(t("已删除策略「{0}」。", policy.name));
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  const policyColumns: TableColumnsType<GuardrailPolicy> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string) => <Text strong>{value}</Text>,
    },
    {
      title: t("方向"),
      dataIndex: "direction",
      key: "direction",
      width: 90,
      render: (value: string) => <Tag>{t(DIRECTION_LABEL[value] ?? value)}</Tag>,
    },
    {
      title: t("动作"),
      dataIndex: "action",
      key: "action",
      width: 90,
      render: (value: string) => <Tag color={actionColor(value)}>{t(ACTION_LABEL[value] ?? value)}</Tag>,
    },
    {
      title: t("规则"),
      dataIndex: "rules",
      key: "rules",
      width: 80,
      render: (rules: unknown[]) => <span className="muted">{rules.length} 条</span>,
    },
    {
      title: t("启用"),
      dataIndex: "enabled",
      key: "enabled",
      width: 80,
      render: (value: boolean, record) => (
        <Switch checked={value} disabled={!canManage} onChange={(checked) => void toggle(record, checked)} />
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 140,
      align: "right",
      render: (_, record) =>
        canManage ? (
          <Inline size={4}>
            <Button size="small" onClick={() => startEdit(record)}>
              {t("编辑")}
            </Button>
            <Popconfirm
              title={t("删除这条策略？")}
              description={t("历史命中事件会一起删除。")}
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

  const eventColumns: TableColumnsType<GuardrailEvent> = [
    {
      title: t("时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <span className="muted">{new Date(value).toLocaleString()}</span>,
    },
    {
      title: t("方向"),
      dataIndex: "direction",
      key: "direction",
      width: 80,
      render: (value: string) => <Tag>{t(DIRECTION_LABEL[value] ?? value)}</Tag>,
    },
    {
      title: t("动作"),
      dataIndex: "action",
      key: "action",
      width: 90,
      render: (value: string) => <Tag color={actionColor(value)}>{t(ACTION_LABEL[value] ?? value)}</Tag>,
    },
    {title: t("规则"), dataIndex: "rule", key: "rule"},
    {
      title: t("内容长度"),
      dataIndex: "content_chars",
      key: "content_chars",
      width: 100,
      render: (value: number) => <span className="muted">{value}</span>,
    },
    {
      title: t("内容哈希"),
      dataIndex: "content_sha256",
      key: "content_sha256",
      width: 150,
      render: (value: string) => <Text code>{value.slice(0, 12)}…</Text>,
    },
    {
      title: "Run",
      dataIndex: "run_id",
      key: "run_id",
      width: 130,
      render: (value: string | null) => <span className="muted">{value ?? "—"}</span>,
    },
  ];

  return (
    <div className="workspace-page" aria-busy={loading || eventsLoading || undefined}>
      <Tabs
        className="workspace-tabs"
        lazy
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: "overview",
            label: t("安全概览"),
            children: (
              <SecurityOverview
                active={activeTab === "overview"}
                showEvents={(source, semantic = false) => {
                  setSemanticOnly(semantic);
                  setEventSource(source);
                  setActiveTab("events");
                }}
              />
            ),
          },
          {
            key: "simulation",
            label: t("策略模拟"),
            children: activeTab === "simulation" ? <SimulationPanel sources={DIRECTION_LABEL} /> : null,
          },
          {
            key: "policies",
            label: t("审核策略"),
            children: (
              <div className="workspace-tabs-pane">
                {!canManage && (
                  <Alert
                    type="info"
                    showIcon
                    style={{marginBottom: 12}}
                    message={t("当前角色只能查看策略；编辑需要 write:policy 权限。")}
                  />
                )}
                <Alert
                  type="info"
                  showIcon
                  style={{marginBottom: 12}}
                  message={t(
                    "自定义策略需启用 GUARDRAIL_ENABLED。机密（L3）起只记录升级为脱敏，绝密（L4）在引擎出错时拦截。记忆写入命中脱敏规则时拒绝写入。",
                  )}
                />
                <Card
                  size="small"
                  title={t("策略")}
                  extra={
                    canManage ? (
                      <Button type="primary" onClick={startCreate}>
                        {t("新建策略")}
                      </Button>
                    ) : (
                      <Tag>{t("只读")}</Tag>
                    )
                  }
                >
                  <Table<GuardrailPolicy>
                    rowKey="id"
                    size="small"
                    columns={policyColumns}
                    dataSource={policies}
                    loading={loading}
                    pagination={false}
                    scroll={{x: 760}}
                    locale={{
                      emptyText: (
                        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有审核策略。")} />
                      ),
                    }}
                  />
                </Card>
              </div>
            ),
          },
          {
            key: "scope",
            label: t("任务授权"),
            children: activeTab === "scope" ? <TaskScopePanel canEdit={canScope} onError={onError} /> : null,
          },
          {
            key: "events",
            label: t("命中事件"),
            children: (
              <div className="workspace-tabs-pane">
                <Card
                  size="small"
                  title={t("命中事件")}
                  extra={
                    <Button size="small" onClick={() => void reloadEvents()}>
                      {t("刷新")}
                    </Button>
                  }
                >
                  <Inline wrap>
                    <Select
                      value={eventSource || "all"}
                      onChange={(v) => setEventSource(v === "all" ? "" : String(v))}
                      options={[
                        {value: "all", label: t("全部来源")},
                        ...Object.entries(DIRECTION_LABEL).map(([value, label]) => ({
                          value,
                          label: t(label),
                        })),
                      ]}
                    />
                    <Select
                      value={semanticOnly ? "semantic" : "all"}
                      onChange={(v) => setSemanticOnly(v === "semantic")}
                      options={[
                        {value: "all", label: t("全部检测方式")},
                        {value: "semantic", label: t("仅语义命中")},
                      ]}
                    />
                    <Text type="secondary">{t("按来源显示最近 100 条事件，不限概览时段。")}</Text>
                  </Inline>
                  <Text as="p" type="secondary">
                    {t("只记录规则名、方向、动作、内容哈希与长度；不存原文，事件表不是第二份内容库。")}
                  </Text>
                  <Table<GuardrailEvent>
                    rowKey="id"
                    size="small"
                    columns={eventColumns}
                    dataSource={events}
                    loading={eventsLoading}
                    pagination={false}
                    scroll={{x: 900}}
                    locale={{
                      emptyText: (
                        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有命中记录。")} />
                      ),
                    }}
                  />
                </Card>
              </div>
            ),
          },
        ]}
      />

      <Modal
        title={editing ? t("编辑审核策略") : t("新建审核策略")}
        open={open}
        width={640}
        onCancel={() => setOpen(false)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText={t("保存")}
        cancelText={t("取消")}
      >
        <div className="ui-dialog-form">
          {formError && <Alert type="error" showIcon message={formError} />}
          <FormItem label={t("名称")}>
            <Input
              maxLength={80}
              value={name}
              placeholder={t("例如：输入 PII 拦截")}
              onChange={(event) => setName(event.target.value)}
            />
          </FormItem>
          <FormItem
            label={t("方向")}
            extra={<small className="muted">{t("输入在调用模型前检查；输出在回复返回前检查。")}</small>}
          >
            <Select
              value={direction}
              onChange={(value) => setDirection(String(value))}
              options={[
                {value: "input", label: t("输入")},
                {value: "output", label: t("输出")},
                {value: "tool_result", label: t("工具结果")},
                {value: "knowledge", label: t("知识片段")},
                {value: "attachment", label: t("附件")},
                {value: "mem_write", label: t("记忆写入")},
                {value: "memory", label: t("记忆召回")},
                {value: "summary", label: t("历史摘要")},
              ]}
            />
          </FormItem>
          <FormItem
            label={t("动作")}
            extra={
              <small className="muted">
                {t(
                  "拦截 = 请求失败并返回 guardrail_blocked；脱敏 = 把命中片段替换为 [REDACTED]；只记录 = 放行但写事件。",
                )}
              </small>
            }
          >
            <Select
              value={action}
              onChange={(value) => setAction(String(value))}
              options={[
                {value: "block", label: t("拦截")},
                {value: "redact", label: t("脱敏")},
                {value: "log", label: t("只记录")},
              ]}
            />
          </FormItem>
          <FormItem
            label={t("规则（JSON 数组）")}
            extra={
              <Inline wrap>
                <Button size="small" onClick={() => void fillPreset("pii")}>
                  {t("填入 PII 预设")}
                </Button>
                <Button size="small" onClick={() => void fillPreset("prompt_injection")}>
                  {t("填入注入检测预设")}
                </Button>
                <Button size="small" onClick={() => void fillPreset("secrets")}>
                  {t("填入密钥预设")}
                </Button>
                <small className="muted">{t("每条：{name, pattern, flags?}；正则在服务端编译校验。")}</small>
              </Inline>
            }
          >
            <Input.TextArea
              rows={12}
              value={rulesText}
              spellCheck={false}
              style={{fontFamily: "ui-monospace, monospace", fontSize: 12}}
              onChange={(event) => setRulesText(event.target.value)}
            />
          </FormItem>
          <FormItem label={t("启用")}>
            <Switch
              checked={enabled}
              onChange={setEnabled}
              checkedChildren={t("开")}
              unCheckedChildren={t("关")}
            />
          </FormItem>
        </div>
      </Modal>
    </div>
  );
}
