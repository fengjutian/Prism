import {useCallback, useEffect, useRef, useState} from "react";
import {
  Tooltip,
  Alert,
  Button,
  Card,
  Empty,
  Input,
  List,
  Modal,
  Pagination,
  Select,
  Inline,
  Spin,
  Switch,
  Tabs,
  Tag,
  Text,
  Upload,
} from "@prism/ui";
import {Plus, List as ListIcon, Puzzle, Server, ShieldCheck} from "lucide-react";
import {ToolAccessPanel} from "./ToolAccessPanel";
import {api} from "../../api";
import {PluginMarketPanel} from "./PluginMarketPanel";
import {PluginMarketDetails} from "./PluginMarketDetails";
import {usePluginConfig} from "./usePluginConfig";
import {ToolAuditPanel} from "./ToolAuditPanel";
import {NetworkEgressEventsPanel} from "./NetworkEgressEventsPanel";
import {ToolRegistrationForm} from "./ToolRegistrationForm";
import {useToolMarketActions} from "./useToolMarketActions";
import type {
  Agent,
  AgentTool,
  MarketPlugin,
  Me,
  McpMarketEntry,
  McpServer,
  Plugin,
  PluginApp,
  PluginConfigField,
  PluginHookList,
  Tool,
} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./tools.css";

/** 已注册工具每页条数：工具会随插件/内建能力持续增长，列表必须能翻页。 */
const TOOL_PAGE_SIZE = 10;
const toolCategories: Record<string, string> = {
  archives: "压缩与解压",
  media: "图片与音视频",
  data: "数据与数据库",
  drawing: "绘图",
  communication: "邮件与日历",
  browser: "浏览器",
  workspace: "工作区与文件",
  artifacts: "产物",
  git: "版本控制",
  knowledge: "知识与记忆",
  agents: "Agent 协作",
  automation: "定时任务",
  skills: "技能",
  web: "联网检索",
  office: "办公",
  execution: "命令执行",
  integrations: "扩展集成",
  general: "通用",
};

export function ToolsPanel({
  agents,
  me,
  onError,
  onOpenApp,
}: {
  onOpenApp?: (app: PluginApp) => void;
  agents: Agent[];
  me: Me | null;
  onError: (err: unknown) => void;
}) {
  const {t, language} = usePreferences();
  const pluginsOnly = Boolean(onOpenApp);
  const [apps, setApps] = useState<PluginApp[]>([]);
  const [tools, setTools] = useState<Tool[]>([]);
  const [toolsLoading, setToolsLoading] = useState(true);
  // 工具列表走服务端分页：总数由后端给，前端只记当前页与每页条数。
  const [toolPage, setToolPage] = useState(1);
  const [toolCategory, setToolCategory] = useState("");
  const toolRequest = useRef(0);
  const [toolPageSize, setToolPageSize] = useState(TOOL_PAGE_SIZE);
  const [toolTotal, setToolTotal] = useState(0);
  const [plugins, setPlugins] = useState<Plugin[]>([]);
  const [hooks, setHooks] = useState<PluginHookList>({bindings: [], available: []});
  const [market, setMarket] = useState<MarketPlugin[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServer[]>([]);
  const [mcpMarket, setMcpMarket] = useState<McpMarketEntry[]>([]);
  const [marketLoading, setMarketLoading] = useState(false);
  const [marketFailed, setMarketFailed] = useState(false);
  /** 市场条目的详情抽屉；null 表示关闭。 */
  const [detail, setDetail] = useState<MarketPlugin | null>(null);
  /** 插件页里的子标签：目录 / 市场。装完后自动切到目录，下一步就是注册。 */
  const [pluginTab, setPluginTab] = useState("catalog");
  /** MCP 页里的子标签：服务器 / 市场。两块内容各自独立，不叠在一屏。 */
  const [mcpTab, setMcpTab] = useState("servers");
  /** 「策略与审计」里的二级标签：工具授权 / 审计日志。两块内容各自独立，不叠在一屏。 */
  const [policySubTab, setPolicySubTab] = useState("permissions");
  const [target] = useState(
    () => new URLSearchParams(window.location.hash.split("?")[1] ?? window.location.search),
  );
  const [agentId, setAgentId] = useState(target.get("agent") || agents[0]?.id || "");
  const requestId = useRef(0);
  const [loadedAgent, setLoadedAgent] = useState("");
  const [agentTools, setAgentTools] = useState<AgentTool[]>([]);
  const [agentToolsLoading, setAgentToolsLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState(target.has("tool") || agentId ? "policy" : "registered");
  const [failed, setFailed] = useState({plugins: false, apps: false, hooks: false, mcp: false});
  const {
    configOpen,
    setConfigOpen,
    configPlugin,
    configFields,
    configValues,
    setConfigValues,
    configLoading,
    loadPluginConfig,
    openPluginConfig,
    savePluginConfigForm,
    resetPluginConfigForm,
  } = usePluginConfig({agentId, onError, setBusy});

  const canWriteTools = me?.permissions.includes("write:tools") ?? false;
  const canWritePolicy = me?.permissions.includes("write:policy") ?? false;
  // 装插件 = 把可执行代码放进服务端插件目录，这是平台超管的权限，
  // 不是租户管理员的 write:tools。
  const canManageMarket = me?.platform_admin ?? false;

  /**
   * 已注册工具的当前页。
   *
   * 分页在服务端做（`GET /tools` 本来就支持 offset/limit）：工具数量会随内建能力
   * 与插件持续增长，一次性拉全量只会在某个上限处**悄悄截断**——列表看起来像
   * 「只有这些工具」，实际后面还有，这比慢更糟。
   */
  const loadTools = useCallback(
    async (page: number, size: number) => {
      const request = ++toolRequest.current;
      setToolsLoading(true);
      try {
        const result = await api.tools((page - 1) * size, size, toolCategory);
        if (request !== toolRequest.current) return;
        const pages = Math.max(1, Math.ceil(result.total / Math.max(1, size)));
        if (page > pages) {
          // 工具被删/停用后页数会缩水：退回最后一页，而不是停在空白页。
          setToolPage(pages);
          return;
        }
        setTools(result.items);
        setToolTotal(result.total);
      } catch (err) {
        if (request === toolRequest.current) onError(err);
      } finally {
        if (request === toolRequest.current) setToolsLoading(false);
      }
    },
    [onError, toolCategory],
  );

  const reload = useCallback(async () => {
    // 每次重载先复位故障标记：上一次失败不该永久挂在界面上
    setFailed((prev) => ({...prev, plugins: false, apps: false, hooks: false}));
    try {
      // 只拉当前页要用的：审计日志动辄几十万行，进插件页就查它属于白烧。
      // 审计留给「策略与审计」标签打开时再加载（见下面的 effect）。
      const [pluginList, hookList, appList] = await Promise.all([
        // 插件端点不可用时降级为空列表，不让整个工具面板挂掉；
        // 但要记下「这是失败」——否则空列表会被读成「没有插件」。
        api.plugins().catch(() => {
          setFailed((prev) => ({...prev, plugins: true}));
          return [] as Plugin[];
        }),
        // 钩子视图同样降级：拿不到就说「状态未知」，不假装「一个都没启用」。
        api.pluginHooks().catch(() => {
          setFailed((prev) => ({...prev, hooks: true}));
          return {bindings: [], available: []} as PluginHookList;
        }),
        pluginsOnly
          ? api.pluginApps().catch(() => {
              setFailed((prev) => ({...prev, apps: true}));
              return [];
            })
          : [],
      ]);
      setApps(appList);
      setPlugins(pluginList);
      setHooks(hookList);
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [onError, pluginsOnly]);

  /**
   * 插件市场：进入页面就拉一次。
   *
   * 之前只在点「搜索」/ 安装后调用，首屏 `market` 恒为空，空态文案
   * 「市场里没有可用插件」会被读成「真的没有」——而真相是**还没请求**。
   * 失败也单独标记：拿不到列表和列表为空是两件事。
   */
  const reloadMarket = useCallback(async () => {
    setMarketLoading(true);
    setMarketFailed(false);
    try {
      setMarket(await api.marketPlugins());
    } catch (err) {
      setMarketFailed(true);
      onError(err);
    } finally {
      setMarketLoading(false);
    }
  }, [onError]);

  const reloadAgentTools = useCallback(
    async (id: string) => {
      const seq = ++requestId.current;
      if (!id) {
        setAgentTools([]);
        setLoadedAgent("");
        setAgentToolsLoading(false);
        return;
      }
      setAgentToolsLoading(true);
      try {
        const {items} = await api.agentTools(id);
        if (seq !== requestId.current) return;
        setAgentTools(items);
        setLoadedAgent(id);
        return items;
      } catch (err) {
        if (seq === requestId.current) {
          setAgentTools([]);
          setLoadedAgent("");
          onError(err);
        }
      } finally {
        if (seq === requestId.current) setAgentToolsLoading(false);
      }
    },
    [onError],
  );

  /** MCP 清单：端点不可用时降级为空列表，不让整个工具面板挂掉。 */
  const reloadMcp = useCallback(async () => {
    setFailed((prev) => ({...prev, mcp: false}));
    try {
      const [serverList, marketList] = await Promise.all([
        api.mcpServers(),
        api.mcpMarket().catch(() => ({entries: []}) as {entries: McpMarketEntry[]}),
      ]);
      setMcpServers(serverList.servers ?? []);
      setMcpMarket(marketList.entries ?? []);
    } catch (err) {
      // 同插件分区：空列表 + 一条「加载失败」，而不是让人以为没配
      setFailed((prev) => ({...prev, mcp: true}));
      onError(err);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);
  useEffect(() => {
    void reloadMarket();
  }, [reloadMarket]);
  useEffect(() => {
    if (!pluginsOnly) void loadTools(toolPage, toolPageSize);
  }, [pluginsOnly, loadTools, toolPage, toolPageSize]);
  useEffect(() => {
    if (!pluginsOnly) void reloadMcp();
  }, [pluginsOnly, reloadMcp]);
  useEffect(() => {
    if (!pluginsOnly) void reloadAgentTools(agentId);
  }, [pluginsOnly, agentId, reloadAgentTools]);
  async function toggle(tool: Tool) {
    setBusy(true);
    try {
      await api.updateTool(tool.id, {enabled: !tool.enabled});
      await loadTools(toolPage, toolPageSize);
      await reloadAgentTools(agentId);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const {
    uploadMarketPackage,
    installMarket,
    uninstallMarket,
    uploadMcpPackage,
    installMcp,
    uninstallMcp,
    installPlugin,
    importedSkills,
    importSkills,
    toggleHook,
    upgradePlugin,
  } = useToolMarketActions({
    setBusy,
    onError,
    reloadMarket,
    reloadMcp,
    reloadPlugins: reload,
    reloadTools: () => loadTools(toolPage, toolPageSize),
    reloadAgentTools: async () => {
      await reloadAgentTools(agentId);
    },
    showCatalog: () => setPluginTab("catalog"),
  });

  /** 配置表单的控件按字段类型生成；类型只有四种，不做自由 JSON。 */
  function renderConfigField(field: PluginConfigField) {
    const raw = configValues[field.name];
    if (field.type === "boolean") {
      return (
        <Switch
          checked={raw === true}
          onChange={(value) => setConfigValues((prev) => ({...prev, [field.name]: value}))}
        />
      );
    }
    if (field.type === "select") {
      return (
        <Select
          style={{width: "100%"}}
          value={typeof raw === "string" ? raw : undefined}
          onChange={(value) => setConfigValues((prev) => ({...prev, [field.name]: value}))}
          options={field.options.map((option) => ({value: option, label: option}))}
        />
      );
    }
    if (field.type === "number") {
      return (
        <Input
          type="number"
          value={raw === undefined || raw === null ? "" : String(raw)}
          onChange={(event) => {
            const text = event.target.value;
            setConfigValues((prev) => ({...prev, [field.name]: text === "" ? undefined : Number(text)}));
          }}
        />
      );
    }
    return (
      <Input
        value={typeof raw === "string" ? raw : ""}
        maxLength={field.max_length}
        onChange={(event) => setConfigValues((prev) => ({...prev, [field.name]: event.target.value}))}
      />
    );
  }

  const pluginPanel = (
    <Card size="small" className="plugin-card">
      <Tabs
        className="plugin-subtabs"
        lazy
        activeKey={pluginTab}
        onChange={setPluginTab}
        items={[
          {
            key: "catalog",
            label: t("插件目录"),
            children: (
              <>
                {failed.apps && (
                  <Alert
                    type="warning"
                    message={t("无法加载插件应用")}
                    action={
                      <Button size="small" onClick={() => void reload()}>
                        {t("重试")}
                      </Button>
                    }
                  />
                )}
                {onOpenApp && apps.length > 0 && (
                  <List
                    className="plugin-app-entries"
                    size="small"
                    header={t("插件应用")}
                    dataSource={apps}
                    renderItem={(app) => (
                      <List.Item
                        actions={[
                          <Button key="open" type="primary" onClick={() => onOpenApp(app)}>
                            {t("打开")}
                          </Button>,
                        ]}
                      >
                        <List.Item.Meta
                          title={app.labels[language] ?? app.labels.en ?? app.name}
                          description={app.description || app.plugin}
                        />
                      </List.Item>
                    )}
                  />
                )}
                <Text as="p" type="secondary">
                  {t("插件由运维放在服务端插件目录里，界面只能发现与装上，不能上传插件代码。")}
                </Text>
                {failed.plugins && (
                  <Alert
                    type="warning"
                    showIcon
                    message={t("插件目录加载失败")}
                    description={t("下面的空列表不代表没有插件——服务端插件接口当前不可用。")}
                    action={
                      <Button size="small" onClick={() => void reload()}>
                        {t("重试")}
                      </Button>
                    }
                  />
                )}
                {!failed.plugins && failed.hooks && (
                  <Alert
                    type="warning"
                    showIcon
                    message={t("钩子状态加载失败")}
                    description={t("插件可以照常使用，但钩子开关显示的状态可能不准。")}
                    action={
                      <Button size="small" onClick={() => void reload()}>
                        {t("重试")}
                      </Button>
                    }
                  />
                )}
                <List
                  className="plugin-grid"
                  size="small"
                  loading={loading}
                  dataSource={plugins}
                  locale={{
                    emptyText: (
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        description={
                          failed.plugins ? t("加载失败：无法判断是否有插件。") : t("插件目录里没有可用插件。")
                        }
                      />
                    ),
                  }}
                  renderItem={(plugin) => {
                    const kindLabel =
                      plugin.kind === "skill" ? t("技能") : plugin.kind === "hook" ? t("钩子") : "";
                    const imported = importedSkills[plugin.name];
                    const hookEnabled = hooks.bindings.some(
                      (binding) => binding.plugin_name === plugin.name && binding.enabled,
                    );
                    return (
                      <List.Item
                        actions={[
                          plugin.kind === "hook" ? (
                            <Switch
                              key="hook"
                              size="small"
                              checked={hookEnabled}
                              disabled={!canWriteTools || busy}
                              checkedChildren={t("启用")}
                              unCheckedChildren={t("停用")}
                              onChange={(value) => void toggleHook(plugin, value)}
                            />
                          ) : plugin.kind === "skill" ? (
                            <Button
                              key="skills"
                              size="small"
                              disabled={!canWriteTools || busy}
                              onClick={() => void importSkills(plugin)}
                            >
                              {t("导入技能")}
                            </Button>
                          ) : (
                            <Button
                              key="install"
                              size="small"
                              disabled={!canWriteTools || busy || plugin.installed}
                              onClick={() => void installPlugin(plugin)}
                            >
                              {plugin.installed ? t("已装上") : t("装上")}
                            </Button>
                          ),
                          plugin.config_fields.length > 0 ? (
                            <Button
                              key="config"
                              size="small"
                              disabled={!canWriteTools || busy || !agentId}
                              onClick={() => openPluginConfig(plugin)}
                            >
                              {t("配置")}
                            </Button>
                          ) : null,
                        ].filter(Boolean)}
                      >
                        <List.Item.Meta
                          title={
                            <Inline size={6} wrap>
                              <span>
                                {plugin.icon ? `${plugin.icon} ` : ""}
                                {plugin.name}
                              </span>
                              <Tag>v{plugin.version}</Tag>
                              {kindLabel && <Tag color="blue">{kindLabel}</Tag>}
                              {plugin.ui?.entry && <Tag color="purple">{t("自带界面")}</Tag>}
                              {imported && (
                                <Tag color="success">{t("已导入 {0} 个技能", imported.length)}</Tag>
                              )}
                            </Inline>
                          }
                          description={
                            <>
                              {plugin.description || t("（无描述）")}
                              {plugin.skills.length ? ` · ${t("{0} 个技能", plugin.skills.length)}` : ""}
                              {plugin.config_fields.length
                                ? ` · ${t("{0} 项可配置", plugin.config_fields.length)}`
                                : ""}
                              {plugin.permissions.length ? ` · ${plugin.permissions.join("、")}` : ""}
                              {plugin.requires_approval ? t(" · 需人工审批") : ""}
                              {plugin.read_only ? t(" · 只读") : ""}
                            </>
                          }
                        />
                      </List.Item>
                    );
                  }}
                />
              </>
            ),
          },
          {
            key: "market",
            label: t("插件市场"),
            children: (
              <PluginMarketPanel
                market={market}
                marketLoading={marketLoading}
                marketFailed={marketFailed}
                canManageMarket={canManageMarket}
                busy={busy}
                reloadMarket={reloadMarket}
                uploadMarketPackage={uploadMarketPackage}
                installMarket={installMarket}
                uninstallMarket={uninstallMarket}
                upgradePlugin={upgradePlugin}
                onSelect={setDetail}
              />
            ),
          },
        ]}
      />
    </Card>
  );

  function renderToolTabs() {
    return (
      <Tabs
        className="workspace-tabs"
        lazy
        activeKey={activeTab}
        onChange={setActiveTab}
        tabBarExtraContent={<Tag>{me?.role ?? "?"}</Tag>}
        items={[
          {
            key: "register",
            icon: <Plus className="workspace-tab-icon" aria-hidden="true" />,
            label: t("注册工具"),
            children: (
              <ToolRegistrationForm
                canWriteTools={canWriteTools}
                busy={busy}
                setBusy={setBusy}
                onError={onError}
                onRegistered={async () => {
                  await loadTools(toolPage, toolPageSize);
                  await reloadAgentTools(agentId);
                }}
              />
            ),
          },
          {
            key: "registered",
            icon: <ListIcon className="workspace-tab-icon" aria-hidden="true" />,
            label: t("已注册"),
            children: (
              <Card size="small" className="tools-registered-card">
                <Select
                  aria-label={t("工具分类")}
                  value={toolCategory || "all"}
                  style={{width: 200, marginBottom: 10}}
                  options={[
                    {value: "all", label: t("全部分类")},
                    ...Object.entries(toolCategories).map(([value, label]) => ({value, label: t(label)})),
                  ]}
                  onChange={(value) => {
                    setToolCategory(value === "all" ? "" : String(value));
                    setToolPage(1);
                  }}
                />
                {/* 列表自己滚动、分页条留在卡片底部：工具行带上介绍后一页 10 行
                    会超出首屏，底部分页若跟着内容跑就会被推到看不见的地方。 */}
                <div className="tool-list-scroll">
                  <List
                    size="small"
                    loading={toolsLoading}
                    dataSource={tools}
                    locale={{
                      emptyText: (
                        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有注册任何工具。")} />
                      ),
                    }}
                    renderItem={(tool) => (
                      <List.Item
                        actions={[
                          <Switch
                            key="toggle"
                            size="small"
                            checked={tool.enabled}
                            loading={busy}
                            disabled={!canWriteTools}
                            onChange={() => void toggle(tool)}
                            checkedChildren={t("启用")}
                            unCheckedChildren={t("停用")}
                          />,
                        ]}
                      >
                        <List.Item.Meta
                          title={
                            <Inline size={6} wrap>
                              <span>{tool.name}</span>
                              {tool.category && <Tag>{t(toolCategories[tool.category] ?? "通用")}</Tag>}
                              {tool.default_allowed && <Tag color="success">{t("平台内建 · 默认放行")}</Tag>}
                              {tool.read_only && <Tag>{t("只读")}</Tag>}
                              {tool.requires_approval && <Tag color="orange">{t("需人工审批")}</Tag>}
                              {!tool.enabled && <Tag>{t("已停用")}</Tag>}
                            </Inline>
                          }
                          description={
                            // 工具名之外最该看见的是「它是干什么的」：描述来自注册时
                            // 的工具定义（内建工具由代码播种），长描述两行封顶，
                            // 全文放 title，悬停可读。
                            <Tooltip title={tool.description?.trim() || undefined}>
                              <div>
                                <p className="tool-intro">{tool.description?.trim() || t("（无描述）")}</p>
                                <small className="muted">{tool.execution_type}</small>
                              </div>
                            </Tooltip>
                          }
                        />
                      </List.Item>
                    )}
                  />
                </div>
                {toolTotal > 0 && (
                  <Pagination
                    current={toolPage}
                    pageSize={toolPageSize}
                    total={toolTotal}
                    showTotal={(count) => t("共 {0} 个工具", count)}
                    onChange={(nextPage, nextSize) => {
                      if (nextSize !== toolPageSize) {
                        setToolPageSize(nextSize);
                        setToolPage(1);
                        return;
                      }
                      setToolPage(nextPage);
                    }}
                  />
                )}
              </Card>
            ),
          },
          {
            key: "plugins",
            icon: <Puzzle className="workspace-tab-icon" aria-hidden="true" />,
            label: t("插件"),
            children: pluginPanel,
          },
          {
            key: "mcp",
            icon: <Server className="workspace-tab-icon" aria-hidden="true" />,
            label: "MCP",
            children: (
              <Card size="small" className="mcp-card">
                <Tabs
                  className="mcp-subtabs"
                  lazy
                  activeKey={mcpTab}
                  onChange={setMcpTab}
                  items={[
                    {
                      key: "servers",
                      label: t("MCP 服务器"),
                      children: (
                        <>
                          <Text as="p" type="secondary">
                            {t("MCP 服务器的启动命令属于宿主级配置：安装与卸载只有平台超管能做。")}
                          </Text>
                          {failed.mcp && (
                            <Alert
                              type="warning"
                              showIcon
                              message={t("MCP 服务器加载失败")}
                              description={t("下面的空列表不代表没有服务器——MCP 接口当前不可用。")}
                              action={
                                <Button size="small" onClick={() => void reloadMcp()}>
                                  {t("重试")}
                                </Button>
                              }
                            />
                          )}
                          <List
                            size="small"
                            dataSource={mcpServers}
                            locale={{
                              emptyText: (
                                <Empty
                                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                                  description={
                                    failed.mcp
                                      ? t("加载失败：无法判断有没有 MCP 服务器。")
                                      : t("还没有声明或安装任何 MCP 服务器。")
                                  }
                                />
                              ),
                            }}
                            renderItem={(server) => (
                              <List.Item
                                actions={
                                  server.source === "installed"
                                    ? [
                                        <Button
                                          key="uninstall"
                                          size="small"
                                          disabled={!canManageMarket || busy}
                                          onClick={() => void uninstallMcp(server.name)}
                                        >
                                          {t("卸载")}
                                        </Button>,
                                      ]
                                    : []
                                }
                              >
                                <List.Item.Meta
                                  title={server.name}
                                  description={
                                    <>
                                      {server.transport === "http" ? (
                                        <>
                                          {server.url ? (
                                            <Text code>{server.url}</Text>
                                          ) : (
                                            <Text type="secondary">{t("远端地址仅平台超管可见")}</Text>
                                          )}
                                          {server.header_keys.length
                                            ? ` · headers: ${server.header_keys.join(", ")}`
                                            : ""}
                                        </>
                                      ) : server.command ? (
                                        <>
                                          <Text code>{server.command}</Text>
                                          {server.args.length ? ` ${server.args.join(" ")}` : ""}
                                        </>
                                      ) : (
                                        <Text type="secondary">{t("命令行仅平台超管可见")}</Text>
                                      )}
                                      {` · ${server.source === "installed" ? t("已安装") : t("环境变量声明")}`}
                                      {server.env_keys.length ? ` · env: ${server.env_keys.join(", ")}` : ""}
                                    </>
                                  }
                                />
                              </List.Item>
                            )}
                          />
                        </>
                      ),
                    },
                    {
                      key: "market",
                      label: t("MCP 市场"),
                      children: (
                        <>
                          <Text as="p" type="secondary">
                            {t("MCP 服务器由运维投放；装上等于让宿主能启动一个进程。")}
                          </Text>
                          <Inline wrap style={{marginBottom: 10}}>
                            {canManageMarket && (
                              <Upload
                                accept=".zip"
                                showUploadList={false}
                                beforeUpload={(file) => {
                                  void uploadMcpPackage(file);
                                  return false;
                                }}
                              >
                                <Button size="small">{t("上传 MCP 服务器包")}</Button>
                              </Upload>
                            )}
                          </Inline>
                          <List
                            size="small"
                            dataSource={mcpMarket}
                            locale={{
                              emptyText: (
                                <Empty
                                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                                  description={t("MCP 市场里没有可用条目。")}
                                />
                              ),
                            }}
                            renderItem={(item) => (
                              <List.Item
                                actions={[
                                  item.installed ? (
                                    <Button
                                      key="uninstall"
                                      size="small"
                                      disabled={!canManageMarket || busy}
                                      onClick={() => void uninstallMcp(item.name)}
                                    >
                                      {t("卸载")}
                                    </Button>
                                  ) : (
                                    <Button
                                      key="install"
                                      size="small"
                                      disabled={!canManageMarket || busy}
                                      onClick={() => void installMcp(item.name)}
                                    >
                                      {t("装上")}
                                    </Button>
                                  ),
                                ]}
                              >
                                <List.Item.Meta
                                  title={item.name}
                                  description={
                                    <>
                                      {item.description || t("（无描述）")}
                                      {item.transport === "http" ? (
                                        item.url ? (
                                          ` · ${item.url}`
                                        ) : (
                                          ` · ${t("远端地址仅平台超管可见")}`
                                        )
                                      ) : item.command ? (
                                        <>
                                          {` · ${item.command}`}
                                          {item.args.length ? ` ${item.args.join(" ")}` : ""}
                                        </>
                                      ) : (
                                        ` · ${t("命令行仅平台超管可见")}`
                                      )}
                                    </>
                                  }
                                />
                              </List.Item>
                            )}
                          />
                        </>
                      ),
                    },
                  ]}
                />
              </Card>
            ),
          },

          {
            key: "policy",
            icon: <ShieldCheck className="workspace-tab-icon" aria-hidden="true" />,
            label: t("工具中心"),
            children: (
              <div className="workspace-tabs-pane">
                <Tabs
                  className="policy-subtabs"
                  lazy
                  activeKey={policySubTab}
                  onChange={setPolicySubTab}
                  items={[
                    {
                      key: "permissions",
                      label: t("工具授权"),
                      children: (
                        <ToolAccessPanel
                          key={agentId}
                          agents={agents}
                          agentId={agentId}
                          onAgent={setAgentId}
                          tools={loadedAgent === agentId ? agentTools : []}
                          loading={agentToolsLoading}
                          writable={canWritePolicy}
                          busy={busy}
                          setBusy={setBusy}
                          reload={reloadAgentTools}
                          initialQuery={target.get("agent") === agentId ? (target.get("tool") ?? "") : ""}
                        />
                      ),
                    },
                    {
                      key: "audit",
                      label: t("审计日志"),
                      children: (
                        <ToolAuditPanel
                          active={activeTab === "policy" && policySubTab === "audit"}
                          onError={onError}
                        />
                      ),
                    },
                    {
                      key: "network",
                      label: t("网络拒绝事件"),
                      children: (
                        <NetworkEgressEventsPanel
                          active={activeTab === "policy" && policySubTab === "network"}
                          onError={onError}
                        />
                      ),
                    },
                  ]}
                />
              </div>
            ),
          },
        ]}
      />
    );
  }

  return (
    <div className="workspace-page" aria-busy={loading || undefined}>
      {pluginsOnly ? pluginPanel : renderToolTabs()}

      {/* 每 Agent 配置：字段与类型全部来自插件清单，界面不猜任何结构。 */}
      <Modal
        open={configOpen}
        title={`${configPlugin?.icon ? `${configPlugin.icon} ` : ""}${configPlugin?.name ?? ""} · ${t("每 Agent 配置")}`}
        onCancel={() => setConfigOpen(false)}
        onOk={() => void savePluginConfigForm()}
        okText={t("保存")}
        cancelText={t("取消")}
        confirmLoading={busy}
      >
        <Inline direction="vertical" size={10} style={{width: "100%"}}>
          <div>
            <label className="muted" htmlFor="plugin-config-agent">
              Agent
            </label>
            <Select
              id="plugin-config-agent"
              value={agentId}
              style={{width: "100%"}}
              aria-label="Agent"
              options={agents.map((item) => ({value: item.id, label: item.name}))}
              onChange={(value) => {
                setAgentId(value);
                if (configPlugin) void loadPluginConfig(configPlugin, value);
              }}
            />
          </div>
          {configLoading ? (
            <Spin />
          ) : configFields.length === 0 ? (
            <Text type="secondary">{t("这个插件没有可配置项。")}</Text>
          ) : (
            configFields.map((field) => (
              <div key={field.name}>
                <label className="muted" htmlFor={`cfg-${field.name}`}>
                  {field.label}
                  {field.required ? " *" : ""}
                </label>
                {renderConfigField(field)}
              </div>
            ))
          )}
          <Button size="small" disabled={busy || !agentId} onClick={() => void resetPluginConfigForm()}>
            {t("恢复默认")}
          </Button>
        </Inline>
      </Modal>

      {/* 市场条目详情：先把「它要什么参数、有什么配置」讲清楚，再决定装不装。 */}
      <PluginMarketDetails detail={detail} onClose={() => setDetail(null)} />
    </div>
  );
}
