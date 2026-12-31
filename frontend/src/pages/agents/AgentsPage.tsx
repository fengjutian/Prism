import {useSearchParams} from "react-router-dom";
import {TeamsPanel} from "../../features/teams/TeamsPanel";
import {useEffect, useMemo, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Pagination,
  Inline,
  Input,
  Table,
  Tag,
  Text,
  Tooltip,
} from "@prism/ui";
import {AgentAvatar} from "@shared/app/AgentAvatar";
import type {TableColumnsType} from "@prism/ui";
import {Plus, Search} from "lucide-react";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import {AgentEditor} from "../../features/agents/AgentEditor";
import {AgentShareModal} from "../../features/agents/AgentShareModal";
import {AgentTemplatePicker} from "../../features/agents/templates/AgentTemplatePicker";
import {PersonaPicker} from "../../features/agents/templates/PersonaPicker";
import type {Agent, BridgeAgentGroup} from "../../types";
import {api} from "../../api";

const DEFAULT_PAGE_SIZE = 10;

type AgentSource = "all" | "default_expert" | "persona" | "custom";
type AgentOrigin = Exclude<AgentSource, "all">;
type DivisionLabelsByLocale = Record<"zh" | "en", Record<string, string>>;

function agentOrigin(
  agent: Agent,
  defaultExpertDivisions: Map<string, string>,
  personaNames: Set<string>,
): AgentOrigin {
  if (agent.persona_code || personaNames.has(agent.name)) return "persona";
  if (defaultExpertDivisions.has(agent.name)) return "default_expert";
  return "custom";
}

/** 分类需要看全部 Agent；接口单页最多 200 条，超过时自动翻页拉全。 */
async function fetchAllAgents(): Promise<Agent[]> {
  const items: Agent[] = [];
  let offset = 0;
  let total = 0;
  do {
    const page = await api.agents(offset, 200, offset === 0, false);
    items.push(...page.items.filter((item) => !item.is_eval));
    total = page.total;
    if (page.items.length === 0) break;
    offset += page.items.length;
  } while (offset < total);
  return items;
}

export function AgentsPage() {
  const [params, setParams] = useSearchParams();
  const showTeams = params.get("tab") === "teams";
  const workspaceAgents = useWorkspace((state) => state.agents);
  const {t, language} = usePreferences();
  const locale = language === "en" ? "en" : "zh";
  const {message} = App.useApp();
  const upsert = useWorkspace((state) => state.upsert);
  const setActive = useWorkspace((state) => state.setActive);
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  const [editing, setEditing] = useState<Agent | null>(null);
  const [open, setOpen] = useState(false);
  const [sharing, setSharing] = useState<Agent | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [templateOpen, setTemplateOpen] = useState(false);
  const [personaOpen, setPersonaOpen] = useState(false);
  const [installingDefaults, setInstallingDefaults] = useState(false);

  // 评测 Agent 在评测中心单独管理。
  // 分页和来源筛选都在前端做，切换分类时不会漏掉后面几页的记录。
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [allItems, setAllItems] = useState<Agent[]>([]);
  const [defaultExpertDivisions, setDefaultExpertDivisions] = useState<Map<string, string>>(() => new Map());
  const [personaNames, setPersonaNames] = useState<Set<string>>(() => new Set());
  const [divisionLabels, setDivisionLabels] = useState<DivisionLabelsByLocale>({zh: {}, en: {}});
  const [divisionOrder, setDivisionOrder] = useState<string[]>([]);
  const [sourceFilter, setSourceFilter] = useState<AgentSource>("all");
  const [divisionFilter, setDivisionFilter] = useState("all");
  const [search, setSearch] = useState("");
  const query = search.trim().toLowerCase();
  const [pageLoading, setPageLoading] = useState(true);
  // 增删改之后让它 +1，触发当前页重新查询（不重置页码）。
  const [reloadKey, setReloadKey] = useState(0);
  // 远程（另一台实例）的 Agent：单列一组，只读。Bridge 未开启时接口 403，静默降级。
  const [remoteGroups, setRemoteGroups] = useState<BridgeAgentGroup[]>([]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: reloadKey 是刷新信号，效果体内不读它
  useEffect(() => {
    let stale = false;
    api
      .bridgeAgents()
      .then((groups) => {
        if (!stale) setRemoteGroups(groups);
      })
      .catch(() => {
        if (!stale) setRemoteGroups([]);
      });
    return () => {
      stale = true;
    };
  }, [reloadKey]);

  const canWrite = me?.permissions.includes("write:agents") ?? false;

  // biome-ignore lint/correctness/useExhaustiveDependencies: reloadKey 是增删改后的重查信号
  useEffect(() => {
    let stale = false;
    setPageLoading(true);
    Promise.all([
      fetchAllAgents(),
      // 模板库按语言存名字；两份都读，切换界面语言后默认专家仍能识别。
      Promise.all([api.agentTemplates("zh"), api.agentTemplates("en")])
        .then((lists) => {
          const defaultExpertDivisions = new Map<string, string>();
          const labels: DivisionLabelsByLocale = {zh: {}, en: {}};
          let order: string[] = [];
          lists.forEach((list, index) => {
            const lang: "zh" | "en" = index === 0 ? "zh" : "en";
            for (const division of list.divisions) labels[lang][division.id] = division.label;
            if (lang === "zh") order = list.divisions.map((division) => division.id);
            for (const template of list.templates) {
              if (template.default_expert) {
                defaultExpertDivisions.set(template.name, template.division);
                if (template.slug === "document-writer") {
                  defaultExpertDivisions.set("Word 专家", template.division);
                  defaultExpertDivisions.set("企业文档专家", template.division);
                }
              }
            }
          });
          if (!order.length) order = lists[1].divisions.map((division) => division.id);
          return {defaultExpertDivisions, labels, order};
        })
        .catch(() => ({
          defaultExpertDivisions: new Map<string, string>(),
          labels: {zh: {}, en: {}} as DivisionLabelsByLocale,
          order: [] as string[],
        })),
      api
        .personas()
        .then((list) => new Set(list.personas.flatMap((persona) => [persona.name_zh, persona.name_en])))
        .catch(() => new Set<string>()),
    ])
      .then(([agents, catalog, personas]) => {
        if (stale) return;
        setAllItems(agents);
        setDefaultExpertDivisions(catalog.defaultExpertDivisions);
        setPersonaNames(personas);
        setDivisionLabels(catalog.labels);
        setDivisionOrder(catalog.order);
      })
      .catch((error) => {
        if (!stale) handleError(error);
      })
      .finally(() => {
        if (!stale) setPageLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [reloadKey, handleError]);

  const categorized = useMemo(
    () =>
      allItems.map((agent) => {
        const source = agentOrigin(agent, defaultExpertDivisions, personaNames);
        return {
          agent,
          source,
          division: source === "default_expert" ? (defaultExpertDivisions.get(agent.name) ?? null) : null,
        };
      }),
    [allItems, defaultExpertDivisions, personaNames],
  );
  const sourceCounts = useMemo(() => {
    const counts: Record<AgentSource, number> = {
      all: categorized.length,
      default_expert: 0,
      persona: 0,
      custom: 0,
    };
    for (const item of categorized) counts[item.source] += 1;
    return counts;
  }, [categorized]);
  const expertDivisionCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const item of categorized) {
      if (item.source !== "default_expert") continue;
      const division = item.division ?? "other";
      counts[division] = (counts[division] ?? 0) + 1;
    }
    return counts;
  }, [categorized]);
  const filteredItems = useMemo(
    () =>
      categorized
        .filter((item) => sourceFilter === "all" || item.source === sourceFilter)
        .filter(
          (item) =>
            sourceFilter !== "default_expert" ||
            divisionFilter === "all" ||
            (item.division ?? "other") === divisionFilter,
        )
        .map((item) => item.agent)
        .filter(
          (agent) =>
            !query ||
            [agent.name, agent.description, agent.model, ...agent.skill_names].some((value) =>
              value?.toLowerCase().includes(query),
            ),
        ),
    [categorized, sourceFilter, divisionFilter, query],
  );
  const total = filteredItems.length;
  const pageItems = filteredItems.slice((page - 1) * pageSize, page * pageSize);

  // 筛选/数据变化后当前页可能超出范围，退回最后一页。
  useEffect(() => {
    const lastPage = Math.max(1, Math.ceil(total / pageSize));
    if (page > lastPage) setPage(lastPage);
  }, [page, pageSize, total]);

  /**
   * 一键安装模板库里标了 default_expert 的专家（含从 Octop 搬来的整批角色）。
   * 装多少个、装哪些由后端模板库决定，前端不维护名单；同名已存在的由服务端跳过，
   * 所以重复点是「补齐」，不会造出 `写作助手-2`。
   */
  async function installDefaults() {
    if (!canWrite || installingDefaults) return;
    setInstallingDefaults(true);
    try {
      const result = await api.installDefaultExperts(locale);
      let hasActiveAgent = Boolean(useWorkspace.getState().activeAgentId);
      for (const agent of result.created) {
        upsert(agent);
        if (!hasActiveAgent) {
          setActive(agent.id);
          hasActiveAgent = true;
        }
      }
      message.success(result.created.length ? t("默认专家已添加。") : t("默认专家已经在列表里了。"));
      // 新装的排在最前面：回到第一页并重查。
      if (result.created.length) {
        setPage(1);
        setReloadKey((value) => value + 1);
      }
    } catch (error) {
      handleError(error);
    } finally {
      setInstallingDefaults(false);
    }
  }

  const columns: TableColumnsType<Agent> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      width: 260,
      render: (value: string, agent) => (
        <div className="agent-identity">
          {/* seed 用 agent.id 而不是名字：改名后头像不变，用户才认得出是同一个 Agent */}
          <AgentAvatar agent={agent} size={38} shape="square" className="agent-identity-avatar" />
          <div className="agent-identity-text">
            <Text ellipsis={{tooltip: value}} className="agent-identity-name">
              {value}
            </Text>
            {agent.description && (
              <Text type="secondary" ellipsis={{tooltip: agent.description}}>
                {agent.description}
              </Text>
            )}
          </div>
        </div>
      ),
    },
    {
      title: t("模型"),
      dataIndex: "model",
      key: "model",
      width: 180,
      render: (value: string) => (
        <Text code ellipsis={{tooltip: value}}>
          {value}
        </Text>
      ),
    },
    {
      title: t("技能"),
      dataIndex: "skill_names",
      key: "skill_names",
      width: 200,
      render: (names: string[]) =>
        names.length ? (
          <div className="agent-skills-cell">
            {names.map((name) => (
              <Tooltip key={name} title={name}>
                <span className="ui-tooltip-anchor">
                  <Tag>{name}</Tag>
                </span>
              </Tooltip>
            ))}
          </div>
        ) : (
          <Text type="secondary">—</Text>
        ),
    },
    {
      title: t("能力"),
      key: "capabilities",
      width: 110,
      render: (_, agent) =>
        agent.supports_image_input ? (
          <Tag color="processing">{t("图片输入")}</Tag>
        ) : (
          <Text type="secondary">—</Text>
        ),
    },
    {
      title: t("更新时间"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 180,
      render: (value: string) => <Text type="secondary">{new Date(value).toLocaleString()}</Text>,
    },
    {
      title: t("操作"),
      key: "actions",
      width: 100,
      align: "right",
      render: (_, agent) => (
        <Inline size={0}>
          <Button
            type="link"
            disabled={!canWrite}
            onClick={() => {
              setEditing(agent);
              setOpen(true);
            }}
          >
            {t("编辑")}
          </Button>
          <Button
            type="link"
            onClick={() => {
              setSharing(agent);
              setShareOpen(true);
            }}
          >
            {t("共享")}
          </Button>
        </Inline>
      ),
    },
  ];

  const sourceOptions: {key: AgentSource; label: string}[] = [
    {key: "all", label: t("全部")},
    {key: "default_expert", label: t("默认专家")},
    {key: "persona", label: t("人设")},
    {key: "custom", label: t("自定义")},
  ];
  const divisionOptions = [
    ...divisionOrder.filter((id) => (expertDivisionCounts[id] ?? 0) > 0),
    ...Object.keys(expertDivisionCounts).filter(
      (id) => id !== "other" && !divisionOrder.includes(id) && (expertDivisionCounts[id] ?? 0) > 0,
    ),
  ];
  const divisionLabelFor = (id: string) => divisionLabels[locale][id] ?? id;

  const filters = (
    <Inline className="agent-source-filter" size={6} wrap>
      {sourceOptions.map((option) => (
        <Button
          key={option.key}
          size="small"
          type={!showTeams && sourceFilter === option.key ? "primary" : "default"}
          onClick={() => {
            if (showTeams) setParams({});
            setSourceFilter(option.key);
            setDivisionFilter("all");
            setPage(1);
          }}
        >
          {option.label}
          <span className="agent-source-count">{sourceCounts[option.key]}</span>
        </Button>
      ))}
      <Button size="small" type={showTeams ? "primary" : "default"} onClick={() => setParams({tab: "teams"})}>
        {t("团队")}
      </Button>
    </Inline>
  );

  if (showTeams) {
    return (
      <TeamsPanel agents={workspaceAgents} canManage={canWrite} onError={handleError} filters={filters} />
    );
  }

  return (
    <div className="workspace-page agents-page">
      {remoteGroups.some((group) => group.agents.length > 0) && (
        <Card
          size="small"
          className="agents-page-card"
          title={t("远程 Agent")}
          extra={<Tag color="blue">{t("只读")}</Tag>}
        >
          {/* 远程 Agent 单列一组：不与本地混排，避免「点了编辑发现改的是别人机器」。 */}
          <Inline direction="vertical" style={{width: "100%"}} size="small">
            {remoteGroups
              .filter((group) => group.agents.length > 0)
              .map((group) => (
                <div key={group.connection_id}>
                  <Inline size={6} wrap>
                    <Tag>{group.connection_name}</Tag>
                    {group.agents.map((remote) => (
                      <Tag key={remote.id} color="processing">
                        {remote.name || remote.remote_id}
                      </Tag>
                    ))}
                  </Inline>
                  <Text as="p" type="secondary" style={{margin: "4px 0 0"}}>
                    {t("来自另一台实例，只能使用，不能编辑或删除。")}
                  </Text>
                </div>
              ))}
          </Inline>
        </Card>
      )}
      <Card
        size="small"
        className="agents-page-card"
        title={t("Agent 管理")}
        extra={
          <Inline>
            <Button
              size="small"
              disabled={!canWrite || installingDefaults}
              loading={installingDefaults}
              onClick={() => void installDefaults()}
            >
              {t("添加默认专家")}
            </Button>
            <Button
              size="small"
              disabled={!canWrite}
              onClick={() => {
                setTemplateOpen(true);
              }}
            >
              {t("从模板创建")}
            </Button>
            <Button
              size="small"
              disabled={!canWrite}
              onClick={() => {
                setPersonaOpen(true);
              }}
            >
              {t("按人设创建")}
            </Button>
            <Button
              type="primary"
              size="small"
              icon={<Plus size={14} />}
              disabled={!canWrite}
              onClick={() => {
                setEditing(null);
                setOpen(true);
              }}
            >
              {t("新建 Agent")}
            </Button>
          </Inline>
        }
      >
        {!canWrite && (
          <Alert
            type="info"
            showIcon
            style={{marginBottom: 12}}
            message={t("当前角色只能查看 Agent，编辑需要 write:agents 权限。")}
          />
        )}
        <div style={{display: "flex", alignItems: "center", flexWrap: "wrap", columnGap: 24}}>
          <div style={{minWidth: 0}}>
            {filters}
            {sourceFilter === "default_expert" && divisionOptions.length > 0 && (
              <Inline className="agent-source-filter agent-division-filter" size={6} wrap>
                <Text type="secondary" className="agent-division-label">
                  {t("分类")}
                </Text>
                <Button
                  size="small"
                  type={divisionFilter === "all" ? "primary" : "default"}
                  onClick={() => {
                    setDivisionFilter("all");
                    setPage(1);
                  }}
                >
                  {t("全部")}
                  <span className="agent-source-count">{sourceCounts.default_expert}</span>
                </Button>
                {divisionOptions.map((id) => (
                  <Button
                    key={id}
                    size="small"
                    type={divisionFilter === id ? "primary" : "default"}
                    onClick={() => {
                      setDivisionFilter(id);
                      setPage(1);
                    }}
                  >
                    {divisionLabelFor(id)}
                    <span className="agent-source-count">{expertDivisionCounts[id] ?? 0}</span>
                  </Button>
                ))}
              </Inline>
            )}
          </div>
          <div style={{width: "min(360px, 100%)", marginBottom: 12}}>
            <Input
              allowClear
              prefix={<Search size={16} aria-hidden="true" />}
              aria-label={t("搜索 Agent")}
              placeholder={t("搜索名称、描述、模型或技能")}
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(1);
              }}
            />
          </div>
        </div>
        <div className="agents-page-table" key={`${page}:${pageSize}:${sourceFilter}:${divisionFilter}`}>
          <Table<Agent>
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={pageItems}
            loading={pageLoading}
            scroll={{x: 1030}}
            pagination={false}
            locale={{
              emptyText: (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={query ? t("没有匹配的 Agent，试试其他关键词或分类。") : t("还没有 Agent。")}
                />
              ),
            }}
          />
        </div>
        {total > 0 && (
          <Pagination
            current={page}
            pageSize={pageSize}
            total={total}
            showTotal={(count) => (locale === "en" ? `${count} agents` : `共 ${count} 个`)}
            onChange={(nextPage, nextSize) => {
              if (nextSize !== pageSize) {
                setPageSize(nextSize);
                setPage(1);
                return;
              }
              setPage(nextPage);
            }}
          />
        )}
      </Card>

      <AgentEditor
        agent={editing}
        open={open}
        onClose={() => setOpen(false)}
        onError={handleError}
        onSaved={(saved) => {
          // 列表按 created_at 倒序，新建的落在第一页第一条：正停在别的页时先回第一页，
          // 否则刚建完的 Agent 在表格里看不到。
          const workspace = useWorkspace.getState();
          const isNew =
            !workspace.agents.some((item) => item.id === saved.id) &&
            !workspace.evalAgents.some((item) => item.id === saved.id);
          upsert(saved);
          setActive(saved.id);
          if (isNew) setPage(1);
          setReloadKey((value) => value + 1);
        }}
      />

      {/* 共享是按组的资源级授权：管理组员的入口在「组织 → 用户组」。 */}
      <AgentShareModal
        agent={sharing}
        open={shareOpen}
        canManage={canWrite}
        onClose={() => setShareOpen(false)}
        onError={handleError}
      />

      {/* 人设同理：创建完直接进编辑器接着调。 */}
      <PersonaPicker
        open={personaOpen}
        onClose={() => setPersonaOpen(false)}
        onError={handleError}
        onCreated={(saved) => {
          upsert(saved);
          setActive(saved.id);
          setEditing(saved);
          setOpen(true);
          setPage(1);
          setReloadKey((value) => value + 1);
        }}
      />

      {/* 从模板创建完直接打开编辑器：模板给的是角色设定，具体怎么用还得自己调。 */}
      <AgentTemplatePicker
        open={templateOpen}
        onClose={() => setTemplateOpen(false)}
        onError={handleError}
        onCreated={(saved) => {
          upsert(saved);
          setActive(saved.id);
          setEditing(saved);
          setOpen(true);
          setPage(1);
          setReloadKey((value) => value + 1);
        }}
      />
    </div>
  );
}
