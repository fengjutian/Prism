import {useEffect, useState} from "react";
import {Link} from "react-router-dom";
import {
  App,
  Alert,
  AutoComplete,
  Button,
  Card,
  Drawer,
  Empty,
  FormItem,
  Input,
  List,
  Modal,
  Select,
  Slider,
  Inline,
  Tag,
  Text,
} from "@prism/ui";
import {api} from "../../api";
import {SkillPicker} from "../skills/SkillPicker";
import {AgentCapabilities, type CapabilityPatch} from "./capabilities/AgentCapabilities";
import {AgentMcpSettings} from "./capabilities/AgentMcpSettings";
import {PptCapabilityPanel} from "./ppt/PptCapabilityPanel";
import type {
  Agent,
  AgentCapabilityReadiness,
  AgentRelease,
  AgentVersion,
  KnowledgeBase,
  Secret,
  SensitivityLevel,
} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {RefreshCw} from "lucide-react";
import {useAuth} from "../../stores/auth";
import {DEFAULT_SYSTEM_PROMPT} from "../../shared/defaultPrompt";

interface Values extends CapabilityPatch {
  name: string;
  description?: string;
  model: string;
  system_prompt: string;
  persona_code?: string | null;
  skill_names: string[];
  secret_names: string[];
  default_knowledge_base_ids: string[];
  /** 可处理的数据级别上限（V0.5）；缺省 L4（不限制）。 */
  sensitivity_cap: SensitivityLevel;
}

const MAX_SKILLS = 20;

/** 新建与编辑共用同一个抽屉：创建走 POST /agents，编辑走 PATCH /agents/{id}。 */
export function AgentEditor({
  agent,
  open,
  onClose,
  onSaved,
  onError,
}: {
  agent: Agent | null;
  open: boolean;
  onClose: () => void;
  onSaved: (agent: Agent) => void;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  // system prompt 的上限由服务端下发（/api/v1/me）。前端不写死：
  // 写死就会比服务端宽（存不回来）或比服务端严（白白少写）。
  const promptLimit = useAuth((state) => state.me)?.system_prompt_max_chars;
  const [draft, setDraft] = useState<Values>({
    name: "",
    description: "",
    model: "",
    system_prompt: DEFAULT_SYSTEM_PROMPT,
    skill_names: [],
    secret_names: [],
    default_knowledge_base_ids: [],
    sensitivity_cap: "L4",
  });
  const [formError, setFormError] = useState("");
  const [personaOptions, setPersonaOptions] = useState<{value: string; label: string}[]>([]);
  const [personaError, setPersonaError] = useState(false);

  useEffect(() => {
    if (!open || !agent) return;
    let active = true;
    setPersonaOptions([]);
    setPersonaError(false);
    void api.personas().then(
      ({personas}) => {
        if (active)
          setPersonaOptions(
            personas.map(({code, nickname_zh}) => ({value: code, label: `${code} · ${nickname_zh}`})),
          );
      },
      () => {
        if (active) setPersonaError(true);
      },
    );
    return () => {
      active = false;
    };
  }, [open, agent]);

  function updateDraft(patch: Partial<Values>) {
    setFormError("");
    setDraft((current) => ({...current, ...patch}));
  }

  function toggleSkill(name: string, checked: boolean) {
    updateDraft({
      skill_names: checked ? [...draft.skill_names, name] : draft.skill_names.filter((item) => item !== name),
    });
  }
  const [saving, setSaving] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [modelDirectoryFailed, setModelDirectoryFailed] = useState(false);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [versions, setVersions] = useState<AgentVersion[]>([]);
  const [loadingVersions, setLoadingVersions] = useState(false);
  const [label, setLabel] = useState("");
  const [busyVersion, setBusyVersion] = useState<string | null>(null);
  const [secrets, setSecrets] = useState<Secret[]>([]);
  const [releases, setReleases] = useState<AgentRelease[]>([]);
  const [loadingReleases, setLoadingReleases] = useState(false);
  const [busyRelease, setBusyRelease] = useState<string | null>(null);
  const [readiness, setReadiness] = useState<AgentCapabilityReadiness | null>(null);
  const unavailable = (code?: string) =>
    readiness?.unavailable_tools.filter((name) => readiness.tool_issues?.[name] === code).join("、") ?? "";

  useEffect(() => {
    if (!open) return;
    setFormError("");
    setDraft({
      name: agent?.name ?? "",
      description: agent?.description ?? "",
      model: agent?.model ?? "",
      system_prompt: agent?.system_prompt ?? DEFAULT_SYSTEM_PROMPT,
      persona_code: agent?.persona_code ?? null,
      skill_names: agent?.skill_names ?? [],
      secret_names: agent?.secret_names ?? [],
      default_knowledge_base_ids: agent?.default_knowledge_base_ids ?? [],
      sensitivity_cap: agent?.sensitivity_cap ?? "L4",
    });
    if (agent) return;
    // 新建时用平台设置的默认模型预填；拿不到就留空，让人手动填。
    let stale = false;
    api
      .defaultModel()
      .then((result) => {
        if (stale || !result.model) return;
        setDraft((current) => (current.model ? current : {...current, model: result.model}));
      })
      .catch(() => {
        /* 默认模型是可选能力，失败不阻塞创建 */
      });
    return () => {
      stale = true;
    };
  }, [agent, open]);

  useEffect(() => {
    if (!open || !agent) {
      setReadiness(null);
      return;
    }
    let stale = false;
    void api.agentCapabilityReadiness(agent.id).then(
      (report) => {
        if (!stale) setReadiness(report);
      },
      () => {
        if (!stale) setReadiness(null);
      },
    );
    return () => {
      stale = true;
    };
  }, [agent, open]);

  useEffect(() => {
    if (!open) {
      setVersionsOpen(false);
      setVersions([]);
      setReleases([]);
      setLabel("");
      return;
    }
    let stale = false;
    // 凭据元数据是可选能力：拿不到也不阻塞保存（没写 SECRETS_KEY 时列表就是空的）
    api
      .secrets()
      .then((items) => {
        if (!stale) setSecrets(items);
      })
      .catch(() => {
        /* 无读权限时忽略 */
      });
    api
      .knowledgeBases()
      .then((page) => {
        if (!stale) setKnowledgeBases(page.items);
      })
      .catch(() => {
        if (!stale) setKnowledgeBases([]);
      });
    return () => {
      stale = true;
    };
  }, [open]);

  /** 模型目录是可选能力：按需拉取，失败也不阻塞手填模型名。 */
  async function loadModels() {
    if (loadingModels) return;
    setModelDirectoryFailed(false);
    setLoadingModels(true);
    try {
      setModels((await api.enabledModels()).models);
    } catch {
      setModelDirectoryFailed(true);
    } finally {
      setLoadingModels(false);
    }
  }

  async function save() {
    if (!draft.name.trim()) {
      setFormError(t("请填写名称"));
      return;
    }
    if (!draft.model.trim()) {
      setFormError(t("请填写模型名"));
      return;
    }
    if (!draft.system_prompt.trim()) {
      setFormError(t("请填写系统提示词"));
      return;
    }
    if (draft.skill_names.length > MAX_SKILLS) {
      setFormError(t("每个 Agent 最多绑定 20 个技能。"));
      return;
    }
    if (draft.default_knowledge_base_ids.length > 5) {
      setFormError(t("每个 Agent 最多绑定 5 个默认知识库。"));
      return;
    }
    setFormError("");
    const values = draft;
    setSaving(true);
    try {
      const payload = {
        name: values.name.trim(),
        description: values.description?.trim() || null,
        model: values.model.trim(),
        system_prompt: values.system_prompt,
        skill_names: values.skill_names ?? [],
        secret_names: values.secret_names ?? [],
        default_knowledge_base_ids: values.default_knowledge_base_ids,
        sensitivity_cap: values.sensitivity_cap,
      };
      const saved = agent
        ? await api.updateAgent(agent.id, {
            tool_names: values.tool_sync ? undefined : values.tool_names,
            tool_sync: values.tool_sync,
            tool_scope: values.tool_scope,
            template_sync: values.template_sync,
            welcome_message: values.welcome_message,
            quick_prompts: values.quick_prompts,
            name: payload.name,
            description: payload.description,
            model: payload.model,
            system_prompt: payload.system_prompt,
            persona_code:
              values.persona_code !== (agent.persona_code ?? null) ? values.persona_code : undefined,
            skill_names: payload.skill_names,
            secret_names: payload.secret_names,
            default_knowledge_base_ids: payload.default_knowledge_base_ids,
            sensitivity_cap: payload.sensitivity_cap,
          })
        : await api.createAgent({...payload, description: payload.description ?? ""});
      message.success(t("Agent 已保存。"));
      onSaved(saved);
      onClose();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  /** 版本历史按需拉取：列表里不含快照全文，点开详情才取正文。 */
  async function refreshVersions(agentId: string) {
    setLoadingVersions(true);
    try {
      setVersions(await api.agentVersions(agentId));
    } catch (error) {
      onError(error);
    } finally {
      setLoadingVersions(false);
    }
  }

  /** 发布列表：stable 与 canary 各至多一条生效。 */
  async function refreshReleases(agentId: string) {
    setLoadingReleases(true);
    try {
      setReleases(await api.agentReleases(agentId));
    } catch (error) {
      onError(error);
    } finally {
      setLoadingReleases(false);
    }
  }

  async function openVersions() {
    if (!agent) return;
    setVersionsOpen(true);
    await refreshVersions(agent.id);
    await refreshReleases(agent.id);
  }

  /** 手动存一版：自动版本覆盖「每次保存后」，这里留的是有意识的里程碑。 */
  async function snapshot() {
    if (!agent) return;
    setBusyVersion("__new__");
    try {
      await api.createAgentVersion(agent.id, label.trim() || null);
      setLabel("");
      message.success(t("已存为新版本。"));
      await refreshVersions(agent.id);
    } catch (error) {
      onError(error);
    } finally {
      setBusyVersion(null);
    }
  }

  /** 回滚只改快照里有的字段（名称/描述/系统提示词/模型/技能），工具授权不动。 */
  async function restore(version: AgentVersion) {
    if (!agent) return;
    setBusyVersion(version.id);
    try {
      const result = await api.restoreAgentVersion(agent.id, version.id);
      if (result.inactive_skills.length) {
        // 回滚成功 ≠ 技能生效：停用的技能在运行时会被跳过，必须当场说清楚
        message.warning(
          t(
            "已回滚到 v{0}，但技能 {1} 已停用，不会生效。",
            version.version,
            result.inactive_skills.join("、"),
          ),
        );
      } else {
        message.success(t("已回滚到 v{0}。", version.version));
      }
      onSaved(result.agent);
      await refreshVersions(agent.id);
    } catch (error) {
      onError(error);
    } finally {
      setBusyVersion(null);
    }
  }

  /** 发布某一版。首发必须是 stable；灰度先发 0%，再由滑杆放开流量。 */
  async function publish(version: AgentVersion, channel: "stable" | "canary") {
    if (!agent) return;
    const key = `publish-${channel}-${version.id}`;
    setBusyVersion(key);
    try {
      await api.publishAgentRelease(agent.id, {version_id: version.id, channel, traffic_percent: 0});
      message.success(
        channel === "stable"
          ? t("已发布 v{0} 为稳定版。", version.version)
          : t("已创建 v{0} 的灰度（当前 0%）。", version.version),
      );
      await refreshReleases(agent.id);
    } catch (error) {
      onError(error);
    } finally {
      setBusyVersion(null);
    }
  }

  async function setTraffic(release: AgentRelease, percent: number) {
    if (!agent) return;
    setBusyRelease(release.id);
    try {
      await api.updateAgentReleaseTraffic(agent.id, release.id, percent);
      message.success(t("灰度比例已调整为 {0}%。", percent));
      await refreshReleases(agent.id);
    } catch (error) {
      onError(error);
    } finally {
      setBusyRelease(null);
    }
  }

  async function promote(release: AgentRelease) {
    if (!agent) return;
    setBusyRelease(release.id);
    try {
      await api.promoteAgentRelease(agent.id, release.id);
      message.success(t("v{0} 已转正，全量生效。", release.version));
      await refreshReleases(agent.id);
    } catch (error) {
      onError(error);
    } finally {
      setBusyRelease(null);
    }
  }

  async function archive(release: AgentRelease) {
    if (!agent) return;
    setBusyRelease(release.id);
    try {
      await api.archiveAgentRelease(agent.id, release.id);
      message.success(t("已撤回 v{0} 的灰度。", release.version));
      await refreshReleases(agent.id);
    } catch (error) {
      onError(error);
    } finally {
      setBusyRelease(null);
    }
  }

  const activeStable = releases.find((item) => item.channel === "stable" && item.status === "active");

  return (
    <Drawer
      title={agent ? t("编辑 Agent") : t("新建 Agent")}
      open={open}
      width={760}
      onClose={onClose}
      destroyOnHidden
      extra={
        <Inline>
          {agent && <Button onClick={() => void openVersions()}>{t("版本历史")}</Button>}
          <Button onClick={onClose}>{t("取消")}</Button>
          <Button type="primary" loading={saving} onClick={() => void save()}>
            {t("保存")}
          </Button>
        </Inline>
      }
    >
      <div className="ui-dialog-form">
        {agent?.tool_scope && (
          <AgentCapabilities
            key={agent.id}
            agent={agent}
            draft={draft}
            apply={updateDraft}
            onError={onError}
            disabled={saving}
          />
        )}
        {agent && !agent.tool_scope && ["PPT 专家", "演示文稿专家"].includes(agent.name) && (
          <PptCapabilityPanel
            key={agent.id}
            agentId={agent.id}
            bound={draft.tool_names ?? agent.tool_names ?? []}
            prompt={draft.system_prompt}
            disabled={saving}
            onTools={(tool_names) => updateDraft({tool_names})}
            onPrompt={(system_prompt) => updateDraft({system_prompt})}
            onError={onError}
          />
        )}
        {readiness?.status === "degraded" && (
          <Alert
            type="warning"
            showIcon
            message={t("该 Agent 的部分能力当前不可用")}
            description={[
              readiness.disabled_skills.length
                ? t("已停用技能：{0}", readiness.disabled_skills.join("、"))
                : "",
              readiness.missing_skills.length ? t("缺失技能：{0}", readiness.missing_skills.join("、")) : "",
              readiness.denied_tools.length
                ? t("未授权工具：{0}", readiness.denied_tools.slice(0, 8).join("、")) +
                  (readiness.denied_tools.length > 8 ? ` +${readiness.denied_tools.length - 8}` : "")
                : "",
              unavailable() ? t("未安装或已停用工具：{0}", unavailable()) : "",
              unavailable("tool_not_found") ? t("未注册工具：{0}", unavailable("tool_not_found")) : "",
              unavailable("tool_disabled") ? t("已停用工具：{0}", unavailable("tool_disabled")) : "",
              unavailable("dependency_missing")
                ? t("缺少运行依赖的工具：{0}", unavailable("dependency_missing"))
                : "",
              readiness.missing_secrets.length
                ? t("缺失凭据：{0}", readiness.missing_secrets.join("、"))
                : "",
            ]
              .filter(Boolean)
              .join("；")}
          />
        )}
        {agent && (
          <Text as="p" type="secondary">
            {t("头像、欢迎语与快捷提示在")}{" "}
            <Link to={`/studio?agent=${agent.id}`} onClick={onClose}>
              {t("Agent Studio")}
            </Link>{" "}
            {t("里编辑。")}
          </Text>
        )}
        <FormItem label={t("名称")} error={formError || undefined}>
          <Input
            maxLength={120}
            placeholder="my-agent"
            value={draft.name}
            onChange={(event) => updateDraft({name: event.target.value})}
          />
        </FormItem>
        <FormItem label={t("描述")}>
          <Input.TextArea
            rows={2}
            maxLength={2000}
            placeholder={t("描述（可选）")}
            value={draft.description ?? ""}
            onChange={(event) => updateDraft({description: event.target.value})}
          />
        </FormItem>
        <FormItem
          label={t("模型")}
          extra={
            <div style={{display: "grid", gap: 8, marginTop: 10}}>
              <Button
                style={{justifySelf: "start"}}
                icon={<RefreshCw size={16} aria-hidden="true" />}
                onClick={() => void loadModels()}
                disabled={loadingModels}
              >
                {loadingModels ? t("加载中…") : t("从服务加载模型列表")}
              </Button>
              {modelDirectoryFailed && (
                <small role="status" className="muted">
                  {t("模型目录不可用，可直接输入模型名。")}
                </small>
              )}
            </div>
          }
        >
          <AutoComplete
            options={models.map((model) => ({value: model}))}
            value={draft.model}
            onChange={(value) => updateDraft({model: value})}
            placeholder={t("选择模型或直接输入")}
          />
        </FormItem>
        <FormItem
          label={t("数据级别上限")}
          extra={
            <Text type="secondary">
              {t("超过上限的数据不会进入这个 Agent 的上下文；默认 L4（不限制）。")}
            </Text>
          }
        >
          <Select
            style={{width: 220}}
            value={draft.sensitivity_cap}
            onChange={(value) => updateDraft({sensitivity_cap: value as SensitivityLevel})}
            options={[
              {value: "L1", label: `L1 · ${t("公开")}`},
              {value: "L2", label: `L2 · ${t("内部")}`},
              {value: "L3", label: `L3 · ${t("机密")}`},
              {value: "L4", label: `L4 · ${t("绝密（不限制）")}`},
            ]}
          />
        </FormItem>
        <FormItem
          label={t("技能绑定")}
          extra={
            <Text type="secondary">{t("每个 Agent 最多绑定 20 个技能，运行时会追加到系统提示词后面。")}</Text>
          }
        >
          {open && <SkillPicker key={agent?.id} bound={draft.skill_names} onToggle={toggleSkill} writable />}
        </FormItem>
        <FormItem label={t("默认知识库")} extra={t("会话手选的知识库优先，每轮最多检索 5 个可读库。")}>
          <Select
            mode="multiple"
            allowClear
            value={draft.default_knowledge_base_ids}
            onChange={(value) => updateDraft({default_knowledge_base_ids: (value as string[]) ?? []})}
            options={[
              ...knowledgeBases
                .filter(
                  (base) =>
                    !base.allowed_agent_ids?.length ||
                    (!!agent && base.allowed_agent_ids.includes(agent.id)) ||
                    draft.default_knowledge_base_ids.includes(base.id),
                )
                .map((base) => ({value: base.id, label: base.name})),
              ...draft.default_knowledge_base_ids
                .filter((id) => !knowledgeBases.some((base) => base.id === id))
                .map((id) => ({value: id, label: id})),
            ]}
          />
        </FormItem>
        <FormItem
          label={t("凭据绑定")}
          extra={
            <Text type="secondary">
              {t("只有绑定过的凭据才能在工具参数里用 {{secret:名称}} 引用；凭据本身在「凭据」页维护。")}
            </Text>
          }
        >
          <Select
            mode="multiple"
            allowClear
            placeholder={t("选择凭据（可空）")}
            value={draft.secret_names}
            onChange={(value) => updateDraft({secret_names: (value as string[]) ?? []})}
            options={secrets.map((secret) => ({
              value: secret.name,
              label: `${secret.name} · v${secret.key_version}`,
            }))}
          />
        </FormItem>
        {agent && (
          <FormItem label={t("运行时人设")} extra={personaError ? t("无法加载人设目录") : undefined}>
            <Select
              disabled={personaOptions.length === 0}
              value={draft.persona_code ?? "none"}
              options={[
                {value: "none", label: t("不叠加人设")},
                ...personaOptions,
                ...(draft.persona_code && !personaOptions.some(({value}) => value === draft.persona_code)
                  ? [{value: draft.persona_code, label: draft.persona_code}]
                  : []),
              ]}
              onChange={(value) => updateDraft({persona_code: value === "none" ? null : String(value)})}
            />
          </FormItem>
        )}
        <FormItem
          label={t("系统提示词")}
          extra={
            <Text type="secondary">
              {t("技能指令会在运行时追加到系统提示词后面，这里只写基础人设与规则。")}
              {promptLimit ? ` ${t("上限 {0} 字符。", String(promptLimit))}` : ""}
            </Text>
          }
        >
          <Input.TextArea
            rows={12}
            maxLength={promptLimit}
            showCount
            value={draft.system_prompt}
            onChange={(event) => updateDraft({system_prompt: event.target.value})}
          />
        </FormItem>
        {open && agent && <AgentMcpSettings key={agent.id} agentId={agent.id} />}
      </div>

      <Modal
        title={t("版本历史")}
        open={versionsOpen}
        width={680}
        onCancel={() => setVersionsOpen(false)}
        footer={null}
        destroyOnHidden
      >
        <Card size="small" title={t("发布")} loading={loadingReleases} style={{marginBottom: 12}}>
          {releases.length ? (
            <List
              size="small"
              dataSource={releases}
              renderItem={(release) => (
                <List.Item
                  actions={
                    release.channel === "canary" && release.status === "active"
                      ? [
                          <Button
                            key="promote"
                            size="small"
                            type="primary"
                            loading={busyRelease === release.id}
                            onClick={() => void promote(release)}
                          >
                            {t("转正")}
                          </Button>,
                          <Button
                            key="archive"
                            size="small"
                            danger
                            loading={busyRelease === release.id}
                            onClick={() => void archive(release)}
                          >
                            {t("撤回")}
                          </Button>,
                        ]
                      : [
                          <Tag key="full" color="success">
                            {t("全量")}
                          </Tag>,
                        ]
                  }
                >
                  <List.Item.Meta
                    title={
                      <Inline>
                        <Tag color={release.channel === "stable" ? "success" : "warning"}>
                          {release.channel === "stable" ? t("稳定版") : t("灰度")}
                        </Tag>
                        <span>v{release.version}</span>
                        {release.label && <Text type="secondary">{release.label}</Text>}
                      </Inline>
                    }
                    description={
                      release.channel === "canary" ? (
                        <div style={{minWidth: 260}}>
                          <Slider
                            min={0}
                            max={99}
                            defaultValue={release.traffic_percent}
                            key={`${release.id}-${release.traffic_percent}`}
                            disabled={busyRelease === release.id}
                            onAfterChange={(value) => void setTraffic(release, value)}
                            tooltip={{formatter: (value) => `${value}%`}}
                          />
                          <Text type="secondary">
                            {t("灰度 {0}% · 其余走稳定版", release.traffic_percent)}
                          </Text>
                        </div>
                      ) : (
                        <Text type="secondary">{t("全量流量")}</Text>
                      )
                    }
                  />
                </List.Item>
              )}
            />
          ) : (
            <Text type="secondary">
              {activeStable
                ? t("还没有生效的发布。")
                : t("还没有发布：先存一版，再点「发布」把某一版定为稳定版。")}
            </Text>
          )}
        </Card>

        <Inline.Compact style={{width: "100%", marginBottom: 12}}>
          <Input
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            placeholder={t("里程碑说明（可选），例如「上线前」")}
            maxLength={120}
          />
          <Button type="primary" loading={busyVersion === "__new__"} onClick={() => void snapshot()}>
            {t("存一版")}
          </Button>
        </Inline.Compact>
        <Text as="p" type="secondary">
          {t(
            "每次保存后自动存版；回滚只恢复名称、描述、系统提示词、模型与技能绑定，不改工具授权。发布之后线上以发布快照为准。",
          )}
        </Text>
        <List
          loading={loadingVersions}
          dataSource={versions}
          locale={{emptyText: <Empty description={t("还没有版本记录。")} />}}
          renderItem={(item) => (
            <List.Item
              actions={[
                <Button
                  key="publish"
                  size="small"
                  loading={busyVersion === `publish-stable-${item.id}`}
                  onClick={() => void publish(item, "stable")}
                >
                  {t("发布")}
                </Button>,
                <Button
                  key="canary"
                  size="small"
                  disabled={!activeStable}
                  loading={busyVersion === `publish-canary-${item.id}`}
                  onClick={() => void publish(item, "canary")}
                >
                  {t("灰度")}
                </Button>,
                <Button
                  key="restore"
                  size="small"
                  disabled={item.is_current}
                  loading={busyVersion === item.id}
                  onClick={() => void restore(item)}
                >
                  {item.is_current ? t("当前版本") : t("回滚")}
                </Button>,
              ]}
            >
              <List.Item.Meta
                title={
                  <Inline>
                    <span>v{item.version}</span>
                    <Tag color={item.source === "manual" ? "blue" : "default"}>
                      {item.source === "manual" ? t("手动存档") : t("自动存档")}
                    </Tag>
                    {item.is_current && <Tag color="success">{t("生效中")}</Tag>}
                    {item.label && <Text>{item.label}</Text>}
                  </Inline>
                }
                description={
                  <Text type="secondary">
                    {new Date(item.created_at).toLocaleString()}
                    {item.changed.length > 0 && ` · ${t("改动：{0}", item.changed.join(", "))}`}
                  </Text>
                }
              />
            </List.Item>
          )}
        />
      </Modal>
    </Drawer>
  );
}
