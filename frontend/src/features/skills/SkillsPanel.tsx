import {useEffect, useState} from "react";
import {
  Alert,
  Button,
  Card,
  Empty,
  Input,
  List,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
} from "../../shared/ui/kit";
import {Upload as UploadIcon, List as ListIcon, Store, Link} from "lucide-react";
import type {TableColumnsType, UploadProps} from "../../shared/ui/kit";

import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent, Page, Skill, SkillHubEntry, SkillPackage} from "../../types";
import {SkillBindings} from "./SkillBindings";
import {OnlineSkills} from "./OnlineSkills";
import "./skills.css";

const MAX_FILE_BYTES = 104003;
const PAGE_SIZE = 100;
const SKILL_ROWS_PER_PAGE = 10;

async function loadAll<T>(fetch: (offset: number, limit: number) => Promise<Page<T>>): Promise<T[]> {
  const items: T[] = [];
  while (true) {
    const page = await fetch(items.length, PAGE_SIZE);
    items.push(...page.items);
    if (!page.items.length || items.length >= page.total) return items;
  }
}

export function SkillsPanel({
  canManage,
  canBind,
  onAgentUpdated,
  onError,
}: {
  canManage: boolean;
  canBind: boolean;
  onAgentUpdated: (agent: Agent) => void;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const [busy, setBusy] = useState(false);
  const [imported, setImported] = useState<Skill | null>(null);
  const [skills, setSkills] = useState<Skill[]>([]);
  const [skillPage, setSkillPage] = useState(1);
  const [hub, setHub] = useState<SkillHubEntry[]>([]);
  const [packages, setPackages] = useState<SkillPackage[]>([]);
  const [hubQuery, setHubQuery] = useState("");
  const [hubLoading, setHubLoading] = useState(false);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentId, setAgentId] = useState("");
  const [loading, setLoading] = useState(true);
  const selectedAgent = agents.find((agent) => agent.id === agentId);
  const skillPageCount = Math.max(1, Math.ceil(skills.length / SKILL_ROWS_PER_PAGE));
  const currentSkillPage = Math.min(skillPage, skillPageCount);
  const skillPageStart = (currentSkillPage - 1) * SKILL_ROWS_PER_PAGE;
  const visibleSkills = skills.slice(skillPageStart, skillPageStart + SKILL_ROWS_PER_PAGE);

  useEffect(() => {
    setSkillPage((page) => Math.min(page, skillPageCount));
  }, [skillPageCount]);

  useEffect(() => {
    let stale = false;
    loadAll(api.skills)
      .then((loadedSkills) => {
        if (!stale) setSkills(loadedSkills);
      })
      .catch((error) => {
        if (!stale) onError(error);
      })
      .finally(() => {
        if (!stale) setLoading(false);
      });
    loadAll(api.agents)
      .then((loadedAgents) => {
        if (!stale) setAgents(loadedAgents);
      })
      .catch((error) => {
        if (!stale) onError(error);
      });
    return () => {
      stale = true;
    };
  }, [onError]);

  function updateAgent(updated: Agent) {
    setAgents((current) => current.map((agent) => (agent.id === updated.id ? updated : agent)));
    onAgentUpdated(updated);
  }

  async function refreshSkills() {
    const loaded = await loadAll(api.skills);
    setSkills(loaded);
  }

  async function toggle(skill: Skill) {
    if (!canManage || busy) return;
    setBusy(true);
    try {
      const updated = await api.setSkillEnabled(skill.id, !skill.enabled);
      setSkills((current) => current.map((item) => (item.id === updated.id ? updated : item)));
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function importFile(file: File) {
    if (!canManage || busy) return;
    if (file.size > MAX_FILE_BYTES) {
      onError(new Error(t("技能文件过大。")));
      return;
    }
    setBusy(true);
    setImported(null);
    try {
      const bytes = await file.arrayBuffer();
      let markdown: string;
      try {
        markdown = new TextDecoder("utf-8", {fatal: true}).decode(bytes);
      } catch {
        throw new Error(t("请使用 UTF-8 编码保存技能文件。"));
      }
      const skill = await api.importSkill(markdown);
      setImported(skill);
      setSkills((current) => [...current, skill].sort((a, b) => a.name.localeCompare(b.name)));
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function loadHub(query?: string) {
    setHubLoading(true);
    try {
      const page = await api.skillHub(query);
      setHub(page.items);
    } catch (error) {
      onError(error);
    } finally {
      setHubLoading(false);
    }
  }

  async function loadPackages() {
    try {
      const page = await api.skillPackages();
      setPackages(page.items);
    } catch (error) {
      onError(error);
    }
  }

  async function installHub(entry: SkillHubEntry) {
    if (!canManage || busy) return;
    setBusy(true);
    try {
      await api.installSkillPackage(entry.id);
      await Promise.all([loadHub(hubQuery || undefined), loadPackages(), refreshSkills()]);
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function uninstallPackage(name: string) {
    if (!canManage || busy) return;
    setBusy(true);
    try {
      await api.uninstallSkillPackage(name);
      await Promise.all([loadHub(hubQuery || undefined), loadPackages(), refreshSkills()]);
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  const uploadProps: UploadProps = {
    accept: ".md,text/markdown",
    multiple: false,
    showUploadList: false,
    disabled: !canManage || busy,
    beforeUpload: (file) => {
      void importFile(file as File);
      return false;
    },
  };

  const columns: TableColumnsType<Skill> = [
    {
      title: t("技能"),
      dataIndex: "name",
      key: "name",
      render: (_, skill) => (
        <div className="skill-cell">
          <Typography.Text strong>{skill.name}</Typography.Text>
          {skill.description && <Typography.Text type="secondary">{skill.description}</Typography.Text>}
        </div>
      ),
    },
    {
      title: t("状态"),
      dataIndex: "enabled",
      key: "enabled",
      width: 110,
      render: (enabled: boolean) =>
        enabled ? <Tag color="success">{t("已启用")}</Tag> : <Tag>{t("已停用")}</Tag>,
    },
    {
      title: t("操作"),
      key: "action",
      width: 110,
      align: "right",
      render: (_, skill) => (
        <Switch
          checked={skill.enabled}
          loading={busy}
          disabled={!canManage}
          checkedChildren={t("启用")}
          unCheckedChildren={t("停用")}
          aria-label={t(skill.enabled ? "停用技能 {0}" : "启用技能 {0}", skill.name)}
          onChange={() => void toggle(skill)}
        />
      ),
    },
  ];

  return (
    <div className="skills-layout">
      <Tabs
        className="workspace-tabs"
        defaultActiveKey="skills"
        items={[
          {
            key: "import",
            icon: <UploadIcon className="workspace-tab-icon" aria-hidden="true" />,
            label: t("导入本地技能"),
            children: (
              <Card size="small" extra={!canManage && <Tag>{t("只读")}</Tag>}>
                {canManage ? (
                  <>
                    <Typography.Paragraph type="secondary">
                      {t("上传 SKILL.md。YAML 文件头提供名称和描述，Markdown 正文成为技能指令。")}
                    </Typography.Paragraph>
                    <Upload {...uploadProps}>
                      <Button
                        icon={<UploadIcon size={16} />}
                        loading={busy}
                        disabled={!canManage}
                        data-testid="skill-upload"
                      >
                        {t("选择 Markdown 技能文件")}
                      </Button>
                    </Upload>
                  </>
                ) : (
                  <Alert type="info" showIcon message={t("导入技能需要管理员权限。")} />
                )}
                {imported && (
                  <Alert
                    style={{marginTop: 12}}
                    type="success"
                    showIcon
                    message={t("已导入技能「{0}」。", imported.name)}
                    description={imported.description}
                  />
                )}
              </Card>
            ),
          },

          {
            key: "skills",
            icon: <ListIcon className="workspace-tab-icon" aria-hidden="true" />,
            label: t("技能列表"),
            children: (
              <Card size="small" className="skill-list-card">
                <div className="skill-list-scroll" key={currentSkillPage}>
                  <Table<Skill>
                    rowKey="id"
                    size="small"
                    columns={columns}
                    dataSource={visibleSkills}
                    loading={loading}
                    pagination={false}
                    locale={{
                      emptyText: (
                        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有技能。")} />
                      ),
                    }}
                  />
                </div>
                {skills.length > 0 && (
                  <nav className="skill-pagination" aria-label={t("技能列表分页")}>
                    <Button
                      disabled={currentSkillPage === 1}
                      onClick={() => setSkillPage(currentSkillPage - 1)}
                    >
                      {t("上一页")}
                    </Button>
                    <Typography.Text type="secondary" aria-live="polite">
                      {t("第 {0} / {1} 页，共 {2} 项", currentSkillPage, skillPageCount, skills.length)}
                    </Typography.Text>
                    <Button
                      disabled={currentSkillPage === skillPageCount}
                      onClick={() => setSkillPage(currentSkillPage + 1)}
                    >
                      {t("下一页")}
                    </Button>
                  </nav>
                )}
              </Card>
            ),
          },

          {
            key: "online",
            icon: <Store className="workspace-tab-icon" aria-hidden="true" />,
            label: "SkillHub.cn",
            children: (
              <OnlineSkills
                canManage={canManage}
                packages={packages}
                onError={onError}
                onInstalled={() => Promise.all([loadPackages(), refreshSkills()])}
              />
            ),
          },
          {
            key: "market",
            icon: <Store className="workspace-tab-icon" aria-hidden="true" />,
            label: t("本地技能包"),
            children: (
              <Card
                size="small"
                extra={
                  <Typography.Text type="secondary">
                    {t("技能包 = SKILL.md + 资源文件；包内不含可执行代码。")}
                  </Typography.Text>
                }
              >
                <Space style={{marginBottom: 10}} wrap>
                  <Input
                    size="small"
                    style={{width: 240}}
                    allowClear
                    placeholder={t("搜索技能包")}
                    value={hubQuery}
                    onChange={(event) => setHubQuery(event.target.value)}
                    onPressEnter={() => void loadHub(hubQuery || undefined)}
                  />
                  <Button
                    size="small"
                    loading={hubLoading}
                    onClick={() => void loadHub(hubQuery || undefined)}
                  >
                    {t("搜索")}
                  </Button>
                </Space>
                <List
                  size="small"
                  loading={hubLoading}
                  dataSource={hub}
                  locale={{
                    emptyText: (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("市场里没有技能包。")} />
                    ),
                  }}
                  renderItem={(entry) => (
                    <List.Item
                      actions={[
                        <Button
                          key="install"
                          size="small"
                          disabled={!canManage || busy || entry.installed}
                          onClick={() => void installHub(entry)}
                        >
                          {entry.installed ? t("已装上") : t("装上")}
                        </Button>,
                      ]}
                    >
                      <List.Item.Meta
                        title={entry.name}
                        description={
                          <>
                            {entry.description || t("（无描述）")}
                            {entry.resources.length ? ` · ${entry.resources.length} ${t("个资源文件")}` : ""}
                          </>
                        }
                      />
                    </List.Item>
                  )}
                />
                {packages.length > 0 && (
                  <>
                    <Typography.Title level={5}>{t("已安装的技能包")}</Typography.Title>
                    <Table<SkillPackage>
                      rowKey="id"
                      size="small"
                      pagination={false}
                      dataSource={packages}
                      columns={[
                        {
                          title: t("技能"),
                          dataIndex: "name",
                          key: "name",
                          render: (_, item) => (
                            <div className="skill-cell">
                              <Typography.Text strong>{item.name}</Typography.Text>
                              {item.description && (
                                <Typography.Text type="secondary">{item.description}</Typography.Text>
                              )}
                            </div>
                          ),
                        },
                        {
                          title: t("资源"),
                          key: "resources",
                          width: 160,
                          render: (_, item) =>
                            item.resources.length ? (
                              <Typography.Text type="secondary">
                                {item.resources.length} {t("个文件")}
                              </Typography.Text>
                            ) : (
                              <Typography.Text type="secondary">{t("无")}</Typography.Text>
                            ),
                        },
                        {
                          title: t("操作"),
                          key: "action",
                          width: 110,
                          align: "right",
                          render: (_, item) => (
                            <Button
                              size="small"
                              danger
                              disabled={!canManage || busy}
                              onClick={() => void uninstallPackage(item.name)}
                            >
                              {t("卸载")}
                            </Button>
                          ),
                        },
                      ]}
                    />
                  </>
                )}
              </Card>
            ),
          },

          {
            key: "bindings",
            icon: <Link className="workspace-tab-icon" aria-hidden="true" />,
            label: t("Agent 技能绑定"),
            children: (
              <Card
                size="small"
                extra={
                  <Typography.Text type="secondary">
                    {t("停用技能后，已有绑定会保留，Agent 运行时会跳过该技能。")}
                  </Typography.Text>
                }
              >
                <Select
                  id="skill-agent"
                  className="skill-agent-select"
                  placeholder={t("选择 Agent")}
                  value={agentId || undefined}
                  onChange={setAgentId}
                  style={{maxWidth: 320, width: "100%"}}
                  options={agents.map((agent) => ({value: agent.id, label: agent.name}))}
                  aria-label={t("选择 Agent")}
                />
                {selectedAgent ? (
                  <SkillBindings
                    key={selectedAgent.id}
                    agent={selectedAgent}
                    skills={skills}
                    canBind={canBind}
                    onUpdated={updateAgent}
                    onError={onError}
                  />
                ) : (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("先选择一个 Agent")} />
                )}
              </Card>
            ),
          },
        ]}
      />
    </div>
  );
}
