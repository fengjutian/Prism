import {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {
  Tooltip,
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Descriptions,
  Drawer,
  Empty,
  Input,
  List,
  Modal,
  Pagination,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
} from "@ui/kit";
import {Plus, List as ListIcon, Puzzle, Server, ShieldCheck} from "lucide-react";
import type {TableColumnsType} from "@ui/kit";
import {api} from "../../api";
import type {
  Agent,
  AgentTool,
  AuditLog,
  AuditVerifyResult,
  MarketPlugin,
  Me,
  McpMarketEntry,
  McpServer,
  Plugin,
  PluginConfigField,
  PluginHookList,
  Tool,
} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import "./tools.css";

const DEFAULT_SCHEMA = `{
  "type": "object",
  "properties": {
    "text": { "type": "string" }
  },
  "required": ["text"],
  "additionalProperties": false
}`;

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

/** 插件市场每页条数：市场是本地目录，客户端分页即可，翻页不必再请求。 */
const MARKET_PAGE_SIZE = 10;

const EXECUTOR_SCHEMA = `{
  "type": "object",
  "properties": {
    "command": { "type": "string" }
  },
  "required": ["command"],
  "additionalProperties": false
}`;

/** 把插件的 input_schema 摊平成详情页要展示的参数行。 */
function schemaParams(schema: Record<string, unknown> | undefined): {
  name: string;
  type: string;
  required: boolean;
  description: string;
}[] {
  const properties = (schema?.properties ?? {}) as Record<string, unknown>;
  const required = new Set(Array.isArray(schema?.required) ? (schema.required as string[]) : []);
  return Object.entries(properties).map(([name, raw]) => {
    const definition = (raw ?? {}) as {type?: unknown; description?: unknown};
    const type = Array.isArray(definition.type)
      ? definition.type.join(" | ")
      : typeof definition.type === "string"
        ? definition.type
        : "any";
    return {
      name,
      type,
      required: required.has(name),
      description: typeof definition.description === "string" ? definition.description : "",
    };
  });
}

export function ToolsPanel({
  agents,
  me,
  onError,
}: {
  agents: Agent[];
  me: Me | null;
  onError: (err: unknown) => void;
}) {
  const {t, language} = usePreferences();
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
  const [marketQuery, setMarketQuery] = useState("");
  const [marketKind, setMarketKind] = useState<"all" | MarketPlugin["kind"]>("all");
  const [marketCategory, setMarketCategory] = useState("all");
  const [marketLoading, setMarketLoading] = useState(false);
  const [marketFailed, setMarketFailed] = useState(false);
  /** 市场条目的详情抽屉；null 表示关闭。 */
  const [detail, setDetail] = useState<MarketPlugin | null>(null);
  const [marketPage, setMarketPage] = useState(1);
  const [marketPageSize, setMarketPageSize] = useState(MARKET_PAGE_SIZE);
  /** 插件页里的子标签：目录 / 市场。装完后自动切到目录，下一步就是注册。 */
  const [pluginTab, setPluginTab] = useState("catalog");
  const [audits, setAudits] = useState<AuditLog[]>([]);
  const [auditActions, setAuditActions] = useState<string[]>([]);
  const [auditActionsLoaded, setAuditActionsLoaded] = useState(false);
  const [auditAction, setAuditAction] = useState<string | undefined>(undefined);
  const [auditResource, setAuditResource] = useState("");
  const [chain, setChain] = useState<AuditVerifyResult | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [target] = useState(
    () => new URLSearchParams(window.location.hash.split("?")[1] ?? window.location.search),
  );
  const [agentId, setAgentId] = useState(target.get("agent") || agents[0]?.id || "");
  const [agentToolsPage, setAgentToolsPage] = useState(1);
  const [agentToolsPageSize, setAgentToolsPageSize] = useState(8);
  const {message} = App.useApp();
  const [agentTools, setAgentTools] = useState<AgentTool[]>([]);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [schema, setSchema] = useState(DEFAULT_SCHEMA);
  const [executionType, setExecutionType] = useState<"builtin" | "executor">("builtin");
  const [runtime, setRuntime] = useState<"shell" | "python">("shell");
  const [image, setImage] = useState("");
  const [needsApproval, setNeedsApproval] = useState(false);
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
  // 每 Agent 配置：字段来自插件清单，值按 Agent 存。
  const [configOpen, setConfigOpen] = useState(false);
  const [configPlugin, setConfigPlugin] = useState<Plugin | null>(null);
  const [configFields, setConfigFields] = useState<PluginConfigField[]>([]);
  const [configValues, setConfigValues] = useState<Record<string, unknown>>({});
  const [configLoading, setConfigLoading] = useState(false);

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

  const marketCategories = useMemo(
    () => [...new Set(market.map((item) => item.category).filter(Boolean))].sort(),
    [market],
  );

  /**
   * 市场是**本地目录**：全量拉一次，筛选在客户端做。
   * 这样输入即过滤，也不用为每次键盘输入打一次服务端；
   * 「刷新」按钮才重新扫描目录（运维刚投放了新包时用）。
   */
  const visibleMarket = useMemo(() => {
    const keyword = marketQuery.trim().toLowerCase();
    return market.filter((item) => {
      if (marketKind !== "all" && item.kind !== marketKind) return false;
      if (marketCategory !== "all" && item.category !== marketCategory) return false;
      if (!keyword) return true;
      const haystack = [
        item.id,
        item.title,
        item.summary,
        item.description,
        item.author,
        item.category,
        ...item.tags,
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(keyword);
    });
  }, [market, marketKind, marketCategory, marketQuery]);

  // 页数会随筛选/刷新变化：当前页越界时夹到最后一页，而不是显示空白。
  const marketPageCount = Math.max(1, Math.ceil(visibleMarket.length / marketPageSize));
  const marketCurrentPage = Math.min(marketPage, marketPageCount);
  const pagedMarket = visibleMarket.slice(
    (marketCurrentPage - 1) * marketPageSize,
    marketCurrentPage * marketPageSize,
  );
  const detailParams = detail ? schemaParams(detail.input_schema) : [];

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

  /** 审计筛选走服务端：动作/资源都是**前缀**匹配，`%` 不会被当成通配符。 */
  const reloadAudits = useCallback(
    async (action?: string, resource?: string) => {
      try {
        const page = await api.auditLogs({limit: 50, action, resource: resource?.trim() || undefined});
        setAudits(page.items);
      } catch (err) {
        onError(err);
      }
    },
    [onError],
  );

  /** 链校验：合规最关心的「记录有没有被改过」，结论要能直接看见。 */
  async function verifyChain() {
    setVerifying(true);
    try {
      setChain(await api.verifyAudit());
    } catch (err) {
      onError(err);
    } finally {
      setVerifying(false);
    }
  }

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
  useEffect(() => {
    // 审计是「策略与审计」标签的内容：不进那个页签就不查，首屏少两个慢查询。
    if (activeTab !== "policy") return;
    void reloadAudits(auditAction, auditResource);
  }, [activeTab, auditAction, auditResource, reloadAudits]);
  useEffect(() => {
    if (activeTab !== "policy" || auditActionsLoaded) return;
    setAuditActionsLoaded(true);
    api
      .auditActions()
      .then(setAuditActions)
      .catch(() => setAuditActions([]));
  }, [activeTab, auditActionsLoaded]);

  function changeType(next: "builtin" | "executor") {
    setExecutionType(next);
    setSchema(next === "executor" ? EXECUTOR_SCHEMA : DEFAULT_SCHEMA);
  }

  async function register() {
    if (!name.trim()) return;
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(schema) as Record<string, unknown>;
    } catch {
      onError(new Error(t("input_schema 不是合法 JSON")));
      return;
    }

    setBusy(true);
    try {
      const payload: {
        name: string;
        description?: string;
        input_schema: Record<string, unknown>;
        execution_type: "builtin" | "executor";
        config?: Record<string, unknown>;
        requires_approval?: boolean;
      } = {
        name: name.trim(),
        description: description.trim(),
        input_schema: parsed,
        execution_type: executionType,
        requires_approval: needsApproval,
      };
      if (executionType === "executor")
        payload.config = {runtime, ...(image.trim() ? {image: image.trim()} : {})};
      await api.createTool(payload);
      setName("");
      setDescription("");
      await loadTools(toolPage, toolPageSize);
      await reloadAgentTools(agentId);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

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

  async function uploadMarketPackage(file: File) {
    setBusy(true);
    try {
      await api.uploadMarketPackage(file);
      await reloadMarket();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function installMarket(item: MarketPlugin) {
    setBusy(true);
    try {
      await api.installMarketPlugin(item.id);
      await Promise.all([reloadMarket(), reload(), loadTools(toolPage, toolPageSize)]);
      // 装上只是放进插件目录；下一步是「注册进本租户」，直接切过去省一次找。
      setPluginTab("catalog");
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function uninstallMarket(item: MarketPlugin) {
    setBusy(true);
    try {
      await api.uninstallMarketPlugin(item.id);
      await Promise.all([reloadMarket(), reload(), loadTools(toolPage, toolPageSize)]);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function uploadMcpPackage(file: File) {
    setBusy(true);
    try {
      await api.uploadMcpPackage(file);
      await reloadMcp();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function installMcp(name: string) {
    setBusy(true);
    try {
      await api.installMcpServer(name);
      await reloadMcp();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function uninstallMcp(name: string) {
    setBusy(true);
    try {
      await api.uninstallMcpServer(name);
      await reloadMcp();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function installPlugin(plugin: Plugin) {
    setBusy(true);
    try {
      await api.registerPlugin(plugin.name);
      await Promise.all([reload(), loadTools(toolPage, toolPageSize)]);
      await reloadAgentTools(agentId);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  /** 已经导入过技能的插件（只用于界面反馈，真实状态在技能库里）。 */
  const [importedSkills, setImportedSkills] = useState<Record<string, string[]>>({});

  async function importSkills(plugin: Plugin) {
    setBusy(true);
    try {
      const result = await api.importPluginSkills(plugin.name);
      setImportedSkills((prev) => ({...prev, [plugin.name]: result.imported}));
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  /** 钩子是租户级开关：启用后它才会在工具调用前后被调用。 */
  async function toggleHook(plugin: Plugin, enabled: boolean) {
    setBusy(true);
    try {
      if (enabled) await api.bindPluginHook(plugin.name);
      else await api.unbindPluginHook(plugin.name);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function upgradePlugin(item: MarketPlugin) {
    setBusy(true);
    try {
      await api.upgradeMarketPlugin(item.id);
      await Promise.all([reloadMarket(), reload(), loadTools(toolPage, toolPageSize)]);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  /**
   * 读某个 Agent 在某个插件上的配置。
   * 换 Agent 时复用同一个函数——配置本来就是 (Agent, 插件) 的笛卡尔积。
   */
  const loadPluginConfig = useCallback(
    async (plugin: Plugin, forAgent: string) => {
      if (!forAgent) return;
      setConfigLoading(true);
      try {
        const result = await api.pluginConfig(plugin.name, forAgent);
        setConfigFields(result.fields);
        setConfigValues(result.config);
      } catch (err) {
        onError(err);
      } finally {
        setConfigLoading(false);
      }
    },
    [onError],
  );

  function openPluginConfig(plugin: Plugin) {
    setConfigPlugin(plugin);
    setConfigFields(plugin.config_fields ?? []);
    setConfigValues({});
    setConfigOpen(true);
    void loadPluginConfig(plugin, agentId);
  }

  async function savePluginConfigForm() {
    if (!configPlugin || !agentId) return;
    setBusy(true);
    try {
      const result = await api.savePluginConfig(configPlugin.name, agentId, configValues);
      setConfigValues(result.config);
      setConfigOpen(false);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function resetPluginConfigForm() {
    if (!configPlugin || !agentId) return;
    setBusy(true);
    try {
      await api.resetPluginConfig(configPlugin.name, agentId);
      await loadPluginConfig(configPlugin, agentId);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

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
      render: (reason: string) => <Typography.Text type="secondary">{reason}</Typography.Text>,
    },
    {
      title: t("授权"),
      key: "actions",
      width: 140,
      align: "right",
      render: (_, item) => (
        <Space size={4}>
          <Button
            size="small"
            disabled={!canWritePolicy || busy}
            onClick={() => void decide(item.name, "allow")}
          >
            {t("允许")}
          </Button>
          <Button
            size="small"
            danger
            disabled={!canWritePolicy || busy}
            onClick={() => void decide(item.name, "deny")}
          >
            {t("拒绝")}
          </Button>
        </Space>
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
              <div className="workspace-tabs-pane">
                {canWriteTools ? (
                  <div className="stack">
                    <Input
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                      placeholder={t("工具名，例如 echo")}
                      aria-label={t("工具名")}
                    />
                    <Input
                      value={description}
                      onChange={(event) => setDescription(event.target.value)}
                      placeholder={t("描述")}
                      aria-label={t("描述")}
                    />
                    <label className="muted" htmlFor="tool-type">
                      {t("类型")}
                    </label>
                    <Select
                      id="tool-type"
                      value={executionType}
                      style={{width: "100%"}}
                      onChange={(value) => changeType(value as "builtin" | "executor")}
                      options={[
                        {value: "builtin", label: t("builtin（内建实现）")},
                        {value: "executor", label: t("executor（Docker 隔离执行）")},
                      ]}
                    />
                    {executionType === "executor" && (
                      <>
                        <label className="muted" htmlFor="tool-runtime">
                          {t("运行时")}
                        </label>
                        <Select
                          id="tool-runtime"
                          value={runtime}
                          style={{width: "100%"}}
                          onChange={(value) => setRuntime(value as "shell" | "python")}
                          options={[
                            {value: "shell", label: "shell"},
                            {value: "python", label: "python"},
                          ]}
                        />
                        <Input
                          value={image}
                          onChange={(event) => setImage(event.target.value)}
                          placeholder={t("镜像（可选，默认 python:3.12-slim）")}
                        />
                      </>
                    )}
                    <Input.TextArea
                      rows={9}
                      spellCheck={false}
                      value={schema}
                      className="mono"
                      onChange={(event) => setSchema(event.target.value)}
                    />
                    <small className="muted">
                      {executionType === "executor"
                        ? t("命令由模型调用时给出，仍需策略放行；服务端要启用 EXECUTOR_ENABLED。")
                        : t("内建实现只有 echo 与 current_time；注册其它名字不会获得执行能力。")}
                    </small>
                    <Checkbox
                      checked={needsApproval}
                      onChange={(event) => setNeedsApproval(event.target.checked)}
                    >
                      {t("执行前需要人工审批")}
                    </Checkbox>
                    <Button type="primary" disabled={busy || !name.trim()} onClick={() => void register()}>
                      {t("注册工具")}
                    </Button>
                  </div>
                ) : (
                  <Typography.Text type="secondary">
                    {t("当前角色只读，注册工具需要 admin。")}
                  </Typography.Text>
                )}
              </div>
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
                            <Space size={6} wrap>
                              <span>{tool.name}</span>
                              {tool.category && <Tag>{t(toolCategories[tool.category] ?? "通用")}</Tag>}
                              {tool.default_allowed && <Tag color="success">{t("平台内建 · 默认放行")}</Tag>}
                              {tool.read_only && <Tag>{t("只读")}</Tag>}
                              {tool.requires_approval && <Tag color="orange">{t("需人工审批")}</Tag>}
                              {!tool.enabled && <Tag>{t("已停用")}</Tag>}
                            </Space>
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
                          <Typography.Paragraph type="secondary">
                            {t("插件由运维放在服务端插件目录里，界面只能发现与装上，不能上传插件代码。")}
                          </Typography.Paragraph>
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
                                      <Space size={6} wrap>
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
                                      </Space>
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
                        <>
                          <Typography.Paragraph type="secondary">
                            {t(
                              "市场里的插件包由运维投放；安装等于把可执行代码放到服务端，只有平台超管能做。",
                            )}
                          </Typography.Paragraph>
                          <Space style={{marginBottom: 10}} wrap>
                            <Input
                              size="small"
                              style={{width: 220}}
                              allowClear
                              placeholder={t("搜索插件（名称 / 描述 / 标签）")}
                              value={marketQuery}
                              onChange={(event) => {
                                setMarketQuery(event.target.value);
                                setMarketPage(1);
                              }}
                            />
                            <Select
                              size="small"
                              style={{width: 110}}
                              value={marketKind}
                              onChange={(value) => {
                                setMarketKind(value as "all" | MarketPlugin["kind"]);
                                setMarketPage(1);
                              }}
                              options={[
                                {value: "all", label: t("全部类型")},
                                {value: "tool", label: t("工具")},
                                {value: "hook", label: t("钩子")},
                                {value: "skill", label: t("技能")},
                              ]}
                            />
                            <Select
                              size="small"
                              style={{width: 140}}
                              value={marketCategory}
                              onChange={(value) => {
                                setMarketCategory(String(value));
                                setMarketPage(1);
                              }}
                              options={[
                                {value: "all", label: t("全部分类")},
                                ...marketCategories.map((category) => ({value: category, label: category})),
                              ]}
                            />
                            <Button size="small" loading={marketLoading} onClick={() => void reloadMarket()}>
                              {t("刷新")}
                            </Button>
                            {visibleMarket.length !== market.length && (
                              <Typography.Text type="secondary">
                                {t("显示 {0} / {1} 个", visibleMarket.length, market.length)}
                              </Typography.Text>
                            )}
                            {canManageMarket && (
                              <Upload
                                accept=".zip"
                                showUploadList={false}
                                beforeUpload={(file) => {
                                  void uploadMarketPackage(file);
                                  return false;
                                }}
                              >
                                <Button size="small">{t("上传插件包")}</Button>
                              </Upload>
                            )}
                          </Space>
                          <List
                            size="small"
                            loading={marketLoading}
                            dataSource={pagedMarket}
                            locale={{
                              emptyText: (
                                <Empty
                                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                                  description={
                                    marketFailed
                                      ? t("插件市场加载失败，点「刷新」重试。")
                                      : market.length && !visibleMarket.length
                                        ? t("没有匹配的插件，换个关键词或分类试试。")
                                        : t("市场里没有可用插件。")
                                  }
                                />
                              ),
                            }}
                            renderItem={(item) => (
                              <List.Item
                                actions={[
                                  <Button key="detail" size="small" onClick={() => setDetail(item)}>
                                    {t("详情")}
                                  </Button>,
                                  item.installed ? (
                                    <Button
                                      key="uninstall"
                                      size="small"
                                      disabled={!canManageMarket || busy}
                                      onClick={() => void uninstallMarket(item)}
                                    >
                                      {t("卸载")}
                                    </Button>
                                  ) : (
                                    <Button
                                      key="install"
                                      size="small"
                                      disabled={!canManageMarket || busy}
                                      onClick={() => void installMarket(item)}
                                    >
                                      {t("装上")}
                                    </Button>
                                  ),
                                  item.installed && item.upgrade_available ? (
                                    <Button
                                      key="upgrade"
                                      type="primary"
                                      size="small"
                                      disabled={!canManageMarket || busy}
                                      onClick={() => void upgradePlugin(item)}
                                    >
                                      {t("升级")}
                                    </Button>
                                  ) : null,
                                ].filter(Boolean)}
                              >
                                <List.Item.Meta
                                  title={
                                    <Space size={6} wrap>
                                      <span>
                                        {item.icon} {item.title}
                                      </span>
                                      <Tag>v{item.version}</Tag>
                                      {item.installed && (
                                        <Tag color="success">{t("已装 v{0}", item.installed_version)}</Tag>
                                      )}
                                      {item.installed && item.upgrade_available && (
                                        <Tag color="orange">{t("有新版本")}</Tag>
                                      )}
                                      {item.kind !== "tool" && (
                                        <Tag color="blue">
                                          {item.kind === "skill" ? t("技能") : t("钩子")}
                                        </Tag>
                                      )}
                                    </Space>
                                  }
                                  description={
                                    <>
                                      {item.summary || item.description || t("（无描述）")}
                                      {item.author ? ` · ${item.author}` : ""}
                                      {item.config_fields.length
                                        ? ` · ${t("{0} 项可配置", item.config_fields.length)}`
                                        : ""}
                                      {item.tags.length ? ` · ${item.tags.join("、")}` : ""}
                                    </>
                                  }
                                />
                              </List.Item>
                            )}
                          />
                          {visibleMarket.length > 0 && (
                            <Pagination
                              current={marketCurrentPage}
                              pageSize={marketPageSize}
                              total={visibleMarket.length}
                              pageSizeOptions={[10, 20, 50]}
                              showTotal={(count) => t("共 {0} 个插件", count)}
                              onChange={(nextPage, nextSize) => {
                                if (nextSize !== marketPageSize) {
                                  setMarketPageSize(nextSize);
                                  setMarketPage(1);
                                  return;
                                }
                                setMarketPage(nextPage);
                              }}
                            />
                          )}
                        </>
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
              <Card size="small" title={t("MCP 服务器")}>
                <Typography.Paragraph type="secondary">
                  {t("MCP 服务器的启动命令属于宿主级配置：安装与卸载只有平台超管能做。")}
                </Typography.Paragraph>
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
                                  <Typography.Text code>{server.url}</Typography.Text>
                                ) : (
                                  <Typography.Text type="secondary">
                                    {t("远端地址仅平台超管可见")}
                                  </Typography.Text>
                                )}
                                {server.header_keys.length
                                  ? ` · headers: ${server.header_keys.join(", ")}`
                                  : ""}
                              </>
                            ) : server.command ? (
                              <>
                                <Typography.Text code>{server.command}</Typography.Text>
                                {server.args.length ? ` ${server.args.join(" ")}` : ""}
                              </>
                            ) : (
                              <Typography.Text type="secondary">{t("命令行仅平台超管可见")}</Typography.Text>
                            )}
                            {` · ${server.source === "installed" ? t("已安装") : t("环境变量声明")}`}
                            {server.env_keys.length ? ` · env: ${server.env_keys.join(", ")}` : ""}
                          </>
                        }
                      />
                    </List.Item>
                  )}
                />

                <Typography.Title level={5} style={{marginTop: 20}}>
                  {t("MCP 市场")}
                </Typography.Title>
                <Typography.Paragraph type="secondary">
                  {t("MCP 服务器由运维投放；装上等于让宿主能启动一个进程。")}
                </Typography.Paragraph>
                <Space wrap style={{marginBottom: 10}}>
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
                </Space>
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
              </Card>
            ),
          },

          {
            key: "policy",
            icon: <ShieldCheck className="workspace-tab-icon" aria-hidden="true" />,
            label: t("策略与审计"),
            children: (
              <div className="workspace-tabs-pane">
                <p className="muted" style={{marginTop: 0}}>
                  {t("按 Agent 维护工具授权（默认拒绝）")}
                </p>
                <Select
                  id="agent-select"
                  value={agentId}
                  onChange={(id) => {
                    setAgentToolsPage(1);
                    setAgentId(id);
                    setFocusedTool(null);
                  }}
                  disabled={busy}
                  style={{width: "100%", marginBottom: 14}}
                  aria-label="Agent"
                  options={agents.map((item) => ({value: item.id, label: item.name}))}
                />
                <Table<AgentTool>
                  rowClassName={(row) => (row.name === focusedTool ? "ant-table-row-selected" : "")}
                  rowKey="name"
                  size="small"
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

                <Typography.Title level={5} style={{marginTop: 20}}>
                  {t("最近审计")}
                </Typography.Title>
                <Space wrap style={{marginBottom: 10}}>
                  <Select
                    value={auditAction}
                    onChange={(value) => setAuditAction(value as string | undefined)}
                    allowClear
                    style={{minWidth: 200}}
                    placeholder={t("按动作前缀筛选")}
                    options={auditActions.map((action) => ({value: action, label: action}))}
                  />
                  <Input
                    value={auditResource}
                    onChange={(event) => setAuditResource(event.target.value)}
                    placeholder={t("按资源前缀筛选，例如 tool:echo")}
                    style={{width: 240}}
                    allowClear
                  />
                  <Button loading={verifying} onClick={() => void verifyChain()}>
                    {t("校验审计链")}
                  </Button>
                  {chain &&
                    (chain.valid ? (
                      <Tag color="success">{t("链完整（已校验 {0} 条）", chain.checked)}</Tag>
                    ) : (
                      <Tag color="error">
                        {t("链在第 {0} 条断裂：{1}", chain.broken_at ?? "?", chain.reason ?? "")}
                      </Tag>
                    ))}
                </Space>
                <List
                  size="small"
                  loading={loading}
                  dataSource={audits}
                  locale={{
                    emptyText: (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("暂无审计记录。")} />
                    ),
                  }}
                  renderItem={(entry) => (
                    <List.Item>
                      <List.Item.Meta
                        title={
                          <span>
                            <Typography.Text code>{entry.action}</Typography.Text>{" "}
                            {entry.decision ? (
                              <Tag color={entry.decision === "deny" ? "error" : "success"}>
                                {entry.decision}
                              </Tag>
                            ) : (
                              <Tag>-</Tag>
                            )}{" "}
                            {entry.resource}
                          </span>
                        }
                        description={`${entry.actor} · ${time(entry.created_at, language)}`}
                      />
                    </List.Item>
                  )}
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
        <Space direction="vertical" size={10} style={{width: "100%"}}>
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
            <Typography.Text type="secondary">{t("这个插件没有可配置项。")}</Typography.Text>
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
        </Space>
      </Modal>

      {/* 市场条目详情：先把「它要什么参数、有什么配置」讲清楚，再决定装不装。 */}
      <Drawer
        open={detail !== null}
        width={520}
        title={detail ? `${detail.icon ? `${detail.icon} ` : ""}${detail.title}` : ""}
        onClose={() => setDetail(null)}
      >
        {detail ? (
          <div className="plugin-detail">
            <Space size={6} wrap>
              <Tag>v{detail.version}</Tag>
              <Tag color="blue">
                {detail.kind === "skill" ? t("技能") : detail.kind === "hook" ? t("钩子") : t("工具")}
              </Tag>
              {detail.category ? <Tag>{detail.category}</Tag> : null}
              {detail.installed ? (
                <Tag color="success">{t("已装 v{0}", detail.installed_version)}</Tag>
              ) : null}
              {detail.installed && detail.upgrade_available ? (
                <Tag color="orange">{t("有新版本")}</Tag>
              ) : null}
            </Space>

            {detail.summary ? <p className="plugin-detail-summary">{detail.summary}</p> : null}
            <Typography.Paragraph type="secondary">
              {detail.description || t("（无描述）")}
            </Typography.Paragraph>
            {detail.tags.length > 0 ? (
              <Space size={4} wrap>
                {detail.tags.map((tag) => (
                  <Tag key={tag}>{tag}</Tag>
                ))}
              </Space>
            ) : null}

            {detail.kind === "tool" && detail.input_schema ? (
              <>
                <Typography.Title level={5} style={{marginTop: 16}}>
                  {t("输入参数")}
                </Typography.Title>
                {detailParams.length === 0 ? (
                  <Typography.Text type="secondary">{t("这个工具没有输入参数。")}</Typography.Text>
                ) : (
                  <ul className="plugin-detail-params">
                    {detailParams.map((param) => (
                      <li key={param.name}>
                        <code>{param.name}</code>
                        <span className="muted">{param.type}</span>
                        {param.required ? <Tag>{t("必填")}</Tag> : null}
                        {param.description ? (
                          <div className="plugin-detail-hint">{param.description}</div>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                )}
              </>
            ) : null}

            {detail.config_fields.length > 0 ? (
              <>
                <Typography.Title level={5} style={{marginTop: 16}}>
                  {t("可配置项（每个 Agent 各自填）")}
                </Typography.Title>
                <ul className="plugin-detail-params">
                  {detail.config_fields.map((field) => (
                    <li key={field.name}>
                      <span>{field.label}</span>
                      <span className="muted">{field.type}</span>
                      {field.default !== undefined && field.default !== null ? (
                        <span className="muted">{t("默认：{0}", String(field.default))}</span>
                      ) : null}
                      {field.options?.length ? (
                        <div className="plugin-detail-hint">{field.options.join(" / ")}</div>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}

            {detail.skills?.length ? (
              <>
                <Typography.Title level={5} style={{marginTop: 16}}>
                  {t("带来的技能")}
                </Typography.Title>
                <Space size={4} wrap>
                  {(detail.skills ?? []).map((skill) => (
                    <Tag key={skill}>{skill}</Tag>
                  ))}
                </Space>
              </>
            ) : null}

            {detail.hooks?.length ? (
              <>
                <Typography.Title level={5} style={{marginTop: 16}}>
                  {t("订阅的事件")}
                </Typography.Title>
                <Space size={4} wrap>
                  {(detail.hooks ?? []).map((event) => (
                    <Tag key={event}>{event}</Tag>
                  ))}
                </Space>
              </>
            ) : null}

            <Typography.Title level={5} style={{marginTop: 16}}>
              {t("属性")}
            </Typography.Title>
            <Descriptions
              items={[
                {key: "author", label: t("作者"), children: detail.author || "-"},
                {
                  key: "permissions",
                  label: t("权限"),
                  children: detail.permissions.length ? detail.permissions.join("、") : "-",
                },
                {key: "readonly", label: t("只读"), children: detail.read_only ? t("是") : t("否")},
                {
                  key: "approval",
                  label: t("需人工审批"),
                  children: detail.requires_approval ? t("是") : t("否"),
                },
                {
                  key: "ui",
                  label: t("界面"),
                  children: detail.ui_entry
                    ? t("插件自带界面")
                    : detail.renderer
                      ? t("内置渲染器：{0}", detail.renderer)
                      : t("默认（JSON）"),
                },
              ]}
            />
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
