import {useCallback, useEffect, useState} from "react";
import {
  App,
  Alert,
  Button,
  Card,
  Empty,
  FormItem,
  Input,
  Modal,
  Popconfirm,
  Select,
  Inline,
  Table,
  Tag,
  Text,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import type {Agent, Team} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

interface TeamForm {
  name: string;
  description?: string;
  supervisor_agent_id: string;
  members: {agent_id: string; role?: string; description?: string}[];
  max_concurrency: number;
  max_runs_per_batch: number;
  token_budget_per_batch?: number;
  cost_budget_micros_per_batch?: number;
  aggregation_strategy: "coordinator" | "consensus" | "review";
}

/**
 * 团队（多 Agent 协作）。
 *
 * 团队只记录「谁协调 + 谁参与 + 各自擅长什么」，不复制 Agent 配置；
 * 协作运行复用普通会话与子代理，所以这里只负责把消息发给协调者。
 */
export function TeamsPanel({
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
  const [items, setItems] = useState<Team[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Team | null>(null);
  const [saving, setSaving] = useState(false);
  const [runTarget, setRunTarget] = useState<Team | null>(null);
  const [runText, setRunText] = useState("");
  const [running, setRunning] = useState(false);
  const [answer, setAnswer] = useState<string | null>(null);
  const [draft, setDraft] = useState<TeamForm>({
    name: "",
    description: "",
    supervisor_agent_id: "",
    members: [],
    max_concurrency: 4,
    max_runs_per_batch: 16,
    aggregation_strategy: "coordinator",
  });
  const [formError, setFormError] = useState("");

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await api.teams());
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  function openCreate() {
    setEditing(null);
    setFormError("");
    setDraft({
      name: "",
      description: "",
      supervisor_agent_id: agents[0]?.id ?? "",
      members: [],
      max_concurrency: 4,
      max_runs_per_batch: 16,
      aggregation_strategy: "coordinator",
    });
    setOpen(true);
  }

  function openEdit(team: Team) {
    setEditing(team);
    setFormError("");
    setDraft({
      name: team.name,
      description: team.description,
      supervisor_agent_id: team.supervisor_agent_id,
      members: team.members.map((member) => ({
        agent_id: member.agent_id,
        role: member.role,
        description: member.description,
      })),
      max_concurrency: team.max_concurrency,
      max_runs_per_batch: team.max_runs_per_batch,
      token_budget_per_batch: team.token_budget_per_batch ?? undefined,
      cost_budget_micros_per_batch: team.cost_budget_micros_per_batch ?? undefined,
      aggregation_strategy: team.aggregation_strategy as TeamForm["aggregation_strategy"],
    });
    setOpen(true);
  }

  function updateDraft(patch: Partial<TeamForm>) {
    setDraft((current) => ({...current, ...patch}));
  }

  function updateMember(index: number, patch: Partial<TeamForm["members"][number]>) {
    setDraft((current) => ({
      ...current,
      members: current.members.map((member, i) => (i === index ? {...member, ...patch} : member)),
    }));
  }

  function addMember() {
    setDraft((current) => ({
      ...current,
      members: [...current.members, {agent_id: "", role: "", description: ""}],
    }));
  }

  function removeMember(index: number) {
    setDraft((current) => ({...current, members: current.members.filter((_, i) => i !== index)}));
  }

  async function save() {
    if (!draft.name.trim()) {
      setFormError(t("请填写名称"));
      return;
    }
    if (!draft.supervisor_agent_id) {
      setFormError(t("请选择协调者"));
      return;
    }
    if (draft.members.some((member) => !member.agent_id)) {
      setFormError(t("请选择成员"));
      return;
    }
    setFormError("");
    const values = draft;
    setSaving(true);
    try {
      const payload = {
        name: values.name.trim(),
        description: values.description?.trim() ?? "",
        supervisor_agent_id: values.supervisor_agent_id,
        members: (values.members ?? []).map((member) => ({
          agent_id: member.agent_id,
          role: member.role?.trim() ?? "",
          description: member.description?.trim() ?? "",
        })),
        max_concurrency: values.max_concurrency,
        max_runs_per_batch: values.max_runs_per_batch,
        token_budget_per_batch: values.token_budget_per_batch,
        cost_budget_micros_per_batch: values.cost_budget_micros_per_batch,
        aggregation_strategy: values.aggregation_strategy,
      };
      if (editing) await api.updateTeam(editing.id, payload);
      else await api.createTeam(payload);
      message.success(t("团队已保存。"));
      setOpen(false);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  async function remove(team: Team) {
    try {
      await api.deleteTeam(team.id);
      message.success(t("已删除团队 {0}。", team.name));
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  async function runTeam() {
    if (!runTarget) return;
    setRunning(true);
    setAnswer(null);
    try {
      const result = await api.runTeam(runTarget.id, runText.trim());
      setAnswer(result.assistant_message.content);
      setRunText("");
      message.success(t("协作运行完成。"));
    } catch (error) {
      onError(error);
    } finally {
      setRunning(false);
    }
  }

  const agentOptions = agents.map((agent) => ({value: agent.id, label: agent.name}));

  const columns: TableColumnsType<Team> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string, team) => (
        <Inline direction="vertical" size={0}>
          <b>{value}</b>
          {team.description && (
            <Text type="secondary" style={{fontSize: 12}}>
              {team.description}
            </Text>
          )}
        </Inline>
      ),
    },
    {title: t("协调者"), dataIndex: "supervisor_name", key: "supervisor_name", width: 140},
    {
      title: t("成员"),
      key: "members",
      render: (_value: unknown, team) => (
        <Inline wrap size={4}>
          {team.members.map((member) => (
            <Tag key={member.agent_id}>
              {member.name}
              {member.role ? ` · ${member.role}` : ""}
            </Tag>
          ))}
        </Inline>
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 220,
      render: (_value: unknown, team) => (
        <Inline>
          <Button
            size="small"
            type="primary"
            disabled={!canManage}
            onClick={() => {
              setRunTarget(team);
              setAnswer(null);
              setRunText("");
            }}
          >
            {t("发起协作")}
          </Button>
          {canManage && (
            <Button size="small" onClick={() => openEdit(team)}>
              {t("编辑")}
            </Button>
          )}
          {canManage && (
            <Popconfirm
              title={t("删除团队 {0}？", team.name)}
              description={t("历史会话会保留，只是不再注入团队清单。")}
              okText={t("删除")}
              cancelText={t("取消")}
              onConfirm={() => void remove(team)}
            >
              <Button size="small" danger>
                {t("删除")}
              </Button>
            </Popconfirm>
          )}
        </Inline>
      ),
    },
  ];

  return (
    <div className="workspace-page">
      <Card
        size="small"
        title={t("团队（多 Agent 协作）")}
        extra={
          canManage ? (
            <Button type="primary" onClick={openCreate}>
              {t("新建团队")}
            </Button>
          ) : (
            <Tag>{t("只读")}</Tag>
          )
        }
      >
        <Inline direction="vertical" size="middle" align="stretch">
          <Alert
            type="info"
            showIcon
            message={t("协调者只能把子任务派给团队成员")}
            description={t(
              "协作复用现有子代理：每次派发是一次完整子运行（自己的会话与运行记录）。成员清单会注入协调者的系统提示词，派发边界由服务端强制。",
            )}
          />

          <Table<Team>
            rowKey="id"
            size="small"
            loading={loading}
            columns={columns}
            dataSource={items}
            pagination={false}
            scroll={{x: 560}}
            locale={{
              emptyText: (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={t("还没有团队。选一个协调者 Agent 和几个成员就能开始。")}
                />
              ),
            }}
          />
        </Inline>
      </Card>

      <Modal
        title={editing ? t("编辑团队") : t("新建团队")}
        open={open}
        width={640}
        onCancel={() => setOpen(false)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText={t("保存")}
        cancelText={t("取消")}
        destroyOnHidden
      >
        <div className="ui-dialog-form">
          <FormItem label={t("名称")} error={formError || undefined}>
            <Input
              maxLength={120}
              placeholder="交付团队"
              value={draft.name}
              onChange={(event) => updateDraft({name: event.target.value})}
            />
          </FormItem>
          <FormItem label={t("描述")}>
            <Input.TextArea
              rows={2}
              maxLength={2000}
              placeholder={t("这个团队负责什么（可选）")}
              value={draft.description ?? ""}
              onChange={(event) => updateDraft({description: event.target.value})}
            />
          </FormItem>
          <FormItem
            label={t("协调者")}
            extra={t("团队会话就是和它对话；它负责拆任务并通过 spawn_subagent 派活。")}
          >
            <Select
              value={draft.supervisor_agent_id}
              onChange={(value) => updateDraft({supervisor_agent_id: String(value)})}
              options={agentOptions}
              placeholder={t("选择 Agent")}
            />
          </FormItem>
          <Inline style={{display: "flex", flexWrap: "wrap"}}>
            <FormItem label={t("最大并发数")}>
              <Input
                type="number"
                min={1}
                max={8}
                value={draft.max_concurrency}
                onChange={(event) => updateDraft({max_concurrency: Number(event.target.value) || 1})}
              />
            </FormItem>
            <FormItem label={t("批次运行上限")}>
              <Input
                type="number"
                min={1}
                max={64}
                value={draft.max_runs_per_batch}
                onChange={(event) => updateDraft({max_runs_per_batch: Number(event.target.value) || 1})}
              />
            </FormItem>
            <FormItem label={t("汇总策略")}>
              <Select
                value={draft.aggregation_strategy}
                onChange={(value) =>
                  updateDraft({aggregation_strategy: String(value) as TeamForm["aggregation_strategy"]})
                }
                options={[
                  {value: "coordinator", label: t("协调者汇总")},
                  {value: "consensus", label: t("多数共识")},
                  {value: "review", label: t("质量评审")},
                ]}
              />
            </FormItem>
          </Inline>
          <Inline style={{display: "flex", flexWrap: "wrap"}}>
            <FormItem label={t("批次 Token 预算")} extra={t("留空表示不单独限制")}>
              <Input
                type="number"
                min={1}
                value={draft.token_budget_per_batch ?? ""}
                onChange={(event) =>
                  updateDraft({
                    token_budget_per_batch: event.target.value ? Number(event.target.value) : undefined,
                  })
                }
              />
            </FormItem>
            <FormItem label={t("批次成本预算（微单位）")} extra={t("留空表示不单独限制")}>
              <Input
                type="number"
                min={1}
                value={draft.cost_budget_micros_per_batch ?? ""}
                onChange={(event) =>
                  updateDraft({
                    cost_budget_micros_per_batch: event.target.value ? Number(event.target.value) : undefined,
                  })
                }
              />
            </FormItem>
          </Inline>
          <div className="muted">{t("成员")}</div>
          {draft.members.map((member, index) => (
            <Inline key={index} align="baseline" style={{display: "flex", marginTop: 6, flexWrap: "wrap"}}>
              <Select
                value={member.agent_id}
                onChange={(value) => updateMember(index, {agent_id: String(value)})}
                options={agentOptions}
                style={{width: 180}}
                placeholder={t("Agent")}
              />
              <Input
                style={{width: 140}}
                maxLength={120}
                placeholder={t("角色，例如 写作")}
                value={member.role ?? ""}
                onChange={(event) => updateMember(index, {role: event.target.value})}
              />
              <Input
                style={{width: 200}}
                maxLength={2000}
                placeholder={t("擅长什么（可选）")}
                value={member.description ?? ""}
                onChange={(event) => updateMember(index, {description: event.target.value})}
              />
              <Button type="text" danger onClick={() => removeMember(index)}>
                {t("移除")}
              </Button>
            </Inline>
          ))}
          <Button type="dashed" block style={{marginTop: 8}} onClick={addMember}>
            {t("添加成员")}
          </Button>
        </div>
      </Modal>

      <Modal
        title={t("与「{0}」协作", runTarget?.name ?? "")}
        open={!!runTarget}
        onCancel={() => {
          setRunTarget(null);
          setAnswer(null);
        }}
        footer={null}
        width={680}
        destroyOnHidden
      >
        <Text as="p" type="secondary">
          {t(
            "消息发给协调者 {0}；它会把子任务派给团队成员，再把结果整合回来。",
            runTarget?.supervisor_name ?? "",
          )}
        </Text>
        <Input.TextArea
          rows={4}
          value={runText}
          onChange={(event) => setRunText(event.target.value)}
          maxLength={20000}
          placeholder={t("描述你要完成的任务")}
        />
        <Inline style={{marginTop: 12}}>
          <Button type="primary" loading={running} disabled={!runText.trim()} onClick={() => void runTeam()}>
            {t("发送")}
          </Button>
        </Inline>
        {answer && (
          <Card size="small" title={t("协调者回复")} style={{marginTop: 12}}>
            <Text as="p" style={{whiteSpace: "pre-wrap", marginBottom: 0}}>
              {answer}
            </Text>
          </Card>
        )}
      </Modal>
    </div>
  );
}
