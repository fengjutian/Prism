import {useCallback, useEffect, useRef, useState} from "react";
import {
  Tooltip,
  Alert,
  App,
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
  Table,
  Tabs,
  Tag,
  Text,
  Upload,
} from "@prism/ui";
import {Plus, List as ListIcon, Puzzle, Server, ShieldCheck} from "lucide-react";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import {PluginMarketPanel} from "./PluginMarketPanel";
import {PluginMarketDetails} from "./PluginMarketDetails";
import {usePluginConfig} from "./usePluginConfig";
import {ToolAuditPanel} from "./ToolAuditPanel";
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
  PluginConfigField,
  PluginHookList,
  Tool,
} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./tools.css";

/** 已注册工具每页条数：工具会随插件/内建能力持续增长，列表必须能翻页。 */
const TOOL_PAGE_SIZE = 10;
const toolCategories: Record<string, string> = {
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
}: {
  agents: Agent[];
  me: Me | null;
  onError: (err: unknown) => void;
}) {
  const {t} = usePreferences();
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
  /** 勾选中的工具：批量允许/拒绝只针对这些行。 */
  const [selectedAgentTools, setSelectedAgentTools] = useState<string[]>([]);
  const [target] = useState(
    () => new URLSearchParams(window.location.hash.split("?")[1] ?? window.location.search),
  );
  const [agentId, setAgentId] = useState(target.get("agent") || agents[0]?.id || "");
  const [agentToolsPage, setAgentToolsPage] = useState(1);
  const [agentToolsPageSize, setAgentToolsPageSize] = useState(8);
  const {message} = App.useApp();
  const [agentTools, setAgentTools] = useState<AgentTool[]>([]);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState(target.has("tool") ? "policy" : "registered");
  const [focusedTool, setFocusedTool] = useState(target.get("tool"));
  useEffect(() => {
    if (!focusedTool || agentId !== target.get("agent")) return;
    const index = agentTools.findIndex((row) => row.name === focusedTool);
    if (index >= 0) setAgentToolsPage(Math.floor(index / agentToolsPageSize) + 1);
  }, [focusedTool, agentId, agentTools, agentToolsPageSize, target]);
  // 端点故障与「确实没有」必须分开：静默降级成空列表，会让 MCP 挂了
  // 看起来像「没配」——用户于是去配一个其实已经配好的东西。
  const [failed, setFailed] = useState({plugins: false, hooks: false, mcp: false});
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
    setFailed((prev) => ({...prev, plugins: false, hooks: false}));
    try {
      // 只拉当前页要用的：审计日志动辄几十万行，进插件页就查它属于白烧。
      // 审计留给「策略与审计」标签打开时再加载（见下面的 effect）。
      const [pluginList, hookList] = await Promise.all([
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
      ]);
      setPlugins(pluginList);
      setHooks(hookList);
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [onError]);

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
      if (!id) {
        setAgentTools([]);
        return;
      }
      try {
        setAgentTools((await api.agentTools(id)).items);
      } catch (err) {
        onError(err);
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
    void loadTools(toolPage, toolPageSize);
  }, [loadTools, toolPage, toolPageSize]);
  useEffect(() => {
    void reloadMcp();
  }, [reloadMcp]);
  useEffect(() => {
    void reloadAgentTools(agentId);
  }, [agentId, reloadAgentTools]);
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
    reloadAgentTools: () => reloadAgentTools(agentId),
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

  async function decide(toolName: string, effect: "allow" | "deny") {
    if (!agentId) return;
    setBusy(true);
    let saved = false;
    try {
      await api.createPolicyRule({agent_id: agentId, tool_name: toolName, effect, priority: 100});
      saved = true;
      const {items} = await api.agentTools(agentId);
      setAgentTools(items);
      const current = items.find((item) => item.name === toolName);
      if (current?.allowed === (effect === "allow")) {
        message.success(`${toolName} · ${t("授权规则已保存并生效")}`);
      } else {
        const reason = current?.reason ? ` · ${current.reason}` : "";
        message.warning(`${toolName} · ${t("授权规则已保存，但未达到预期裁决")}${reason}`);
      }
      await reload();
    } catch {
      message.error(`${toolName} · ${saved ? t("授权规则已保存，但刷新失败") : t("授权规则保存失败")}`);
    } finally {
      setBusy(false);
    }
  }

  /** 批量授权：对勾选的工具逐条写入同样的规则，最后统一刷新一次列表。 */
  async function decideBatch(effect: "allow" | "deny") {
    if (!agentId || selectedAgentTools.length === 0) return;
    setBusy(true);
    const names = selectedAgentTools;
    try {
      const results = await Promise.allSettled(
        names.map((toolName) =>
          api.createPolicyRule({agent_id: agentId, tool_name: toolName, effect, priority: 100}),
        ),
      );
      const saved = results.filter((result) => result.status === "fulfilled").length;
      if (saved > 0) await reloadAgentTools(agentId);
      setSelectedAgentTools([]);
      if (saved === names.length) {
        message.success(t("已批量授权 {0} 个工具", saved));
      } else {
        message.warning(t("已授权 {0}/{1} 个工具，其余保存失败", saved, names.length));
      }
    } finally {
      setBusy(false);
    }
  }

  const agentToolColumns: TableColumnsType<AgentTool> = [
    {title: t("工具"), dataIndex: "name", key: "name"},
    {
      title: t("可用"),
      dataIndex: "allowed",
      key: "allowed",
      width: 90,
      render: (allowed: boolean) =>
        allowed ? <Tag color="success">{t("允许")}</Tag> : <Tag color="error">{t("拒绝")}</Tag>,
    },
    {
      title: t("裁决原因"),
      dataIndex: "reason",
      key: "reason",
      render: (reason: string) => <Text type="secondary">{reason}</Text>,
    },
    {
      title: t("授权"),
      key: "actions",
      width: 140,
      align: "right",
      // 一行只给一个能改变当前状态的操作：已允许的可「拒绝」，已拒绝的可「允许」。
      render: (_, item) =>
        item.allowed ? (
          <Button
            size="small"
            danger
            disabled={!canWritePolicy || busy}
            onClick={() => void decide(item.name, "deny")}
          >
            {t("拒绝")}
          </Button>
        ) : (
          <Button
            size="small"
            disabled={!canWritePolicy || busy}
            onClick={() => void decide(item.name, "allow")}
          >
            {t("允许")}
          </Button>
        ),
    },
  ];

  return (
    <div className="workspace-page">
      <Tabs
        className="workspace-tabs"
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
            children: (
              <Card size="small" className="plugin-card">
                <Tabs
                  className="plugin-subtabs"
                  activeKey={pluginTab}
                  onChange={setPluginTab}
                  items={[
                    {
                      key: "catalog",
                      label: t("插件目录"),
                      children: (
                        <>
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
                            size="small"
                            loading={loading}
                            dataSource={plugins}
                            locale={{
                              emptyText: (
                                <Empty
                                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                                  description={
                                    failed.plugins
                                      ? t("加载失败：无法判断是否有插件。")
                                      : t("插件目录里没有可用插件。")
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
                                        {plugin.skills.length
                                          ? ` · ${t("{0} 个技能", plugin.skills.length)}`
                                          : ""}
                                        {plugin.config_fields.length
                                          ? ` · ${t("{0} 项可配置", plugin.config_fields.length)}`
                                          : ""}
                                        {plugin.permissions.length
                                          ? ` · ${plugin.permissions.join("、")}`
                                          : ""}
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
            ),
          },
          {
            key: "mcp",
            icon: <Server className="workspace-tab-icon" aria-hidden="true" />,
            label: "MCP",
            children: (
              <Card size="small" className="mcp-card">
                <Tabs
                  className="mcp-subtabs"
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
            label: t("策略与审计"),
            children: (
              <div className="workspace-tabs-pane">
                <Tabs
                  className="policy-subtabs"
                  activeKey={policySubTab}
                  onChange={setPolicySubTab}
                  items={[
                    {
                      key: "permissions",
                      label: t("工具授权"),
                      children: (
                        <>
                          <p className="muted" style={{marginTop: 0}}>
                            {t("按 Agent 维护工具授权（默认拒绝）")}
                          </p>
                          <div className="policy-toolbar">
                            <Select
                              id="agent-select"
                              value={agentId}
                              onChange={(id) => {
                                setAgentToolsPage(1);
                                setAgentId(id);
                                setFocusedTool(null);
                                setSelectedAgentTools([]);
                              }}
                              disabled={busy}
                              style={{width: 320, maxWidth: "100%"}}
                              aria-label="Agent"
                              options={agents.map((item) => ({value: item.id, label: item.name}))}
                            />
                            {selectedAgentTools.length > 0 && (
                              <Inline size={6}>
                                <Text type="secondary">{t("已选 {0} 项", selectedAgentTools.length)}</Text>
                                <Button
                                  size="small"
                                  disabled={!canWritePolicy || busy}
                                  onClick={() => void decideBatch("allow")}
                                >
                                  {t("批量允许")}
                                </Button>
                                <Button
                                  size="small"
                                  danger
                                  disabled={!canWritePolicy || busy}
                                  onClick={() => void decideBatch("deny")}
                                >
                                  {t("批量拒绝")}
                                </Button>
                              </Inline>
                            )}
                          </div>
                          <Table<AgentTool>
                            rowClassName={(row) => (row.name === focusedTool ? "ant-table-row-selected" : "")}
                            rowKey="name"
                            size="small"
                            rowSelection={{
                              selectedRowKeys: selectedAgentTools,
                              onChange: (keys) => setSelectedAgentTools(keys),
                            }}
                            columns={agentToolColumns}
                            dataSource={agentTools.slice(
                              (agentToolsPage - 1) * agentToolsPageSize,
                              agentToolsPage * agentToolsPageSize,
                            )}
                            pagination={false}
                            scroll={{x: 520}}
                            locale={{
                              emptyText: (
                                <Empty
                                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                                  description={t("该 Agent 名下还没有可展示的工具。")}
                                />
                              ),
                            }}
                          />

                          {agentTools.length > 8 && (
                            <Pagination
                              current={agentToolsPage}
                              pageSize={agentToolsPageSize}
                              pageSizeOptions={[8, 16, 32]}
                              total={agentTools.length}
                              showTotal={(count) => t("共 {0} 个工具", count)}
                              onChange={(page, pageSize) => {
                                setAgentToolsPage(pageSize === agentToolsPageSize ? page : 1);
                                setFocusedTool(null);
                                setAgentToolsPageSize(pageSize);
                              }}
                            />
                          )}
                        </>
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
                  ]}
                />
              </div>
            ),
          },
        ]}
      />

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
