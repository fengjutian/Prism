import type {
  AgentTool,
  MarketPlugin,
  McpMarketEntry,
  McpMarketList,
  McpServer,
  McpServerList,
  Page,
  Plugin,
  PluginApp,
  PluginConfig,
  PluginHookBinding,
  PluginHookList,
  Tool,
} from "../types";
import {getApiBase} from "./config";
import {ApiError, authedInit, describeError, request, tokenStore} from "./transport";

export const toolingApi = {
  changeToolAccess: (agentId: string, tools: string[], effect: "allow" | "deny", bindOnly = false) =>
    request<string[]>(`/agents/${agentId}/tool-access`, {
      method: "PUT",
      body: JSON.stringify({tools, effect, bind_only: bindOnly || undefined}),
    }),
  saveShellSettings: (
    agentId: string,
    mode: NonNullable<AgentTool["shell_mode"]>,
    runtime: NonNullable<AgentTool["shell_runtime"]>,
  ) =>
    request<void>(`/agents/${agentId}/shell-settings`, {
      method: "PUT",
      body: JSON.stringify({mode, runtime}),
    }),
  tools: (offset = 0, limit = 50, category = "") =>
    request<Page<Tool>>(
      `/tools?offset=${offset}&limit=${limit}${category ? `&category=${encodeURIComponent(category)}` : ""}`,
    ),
  createTool: (data: {
    name: string;
    description?: string;
    input_schema?: Record<string, unknown>;
    output_schema?: Record<string, unknown> | null;
    requires_approval?: boolean;
    execution_type?: "builtin" | "mcp" | "executor";
    config?: Record<string, unknown>;
  }) => request<Tool>("/tools", {method: "POST", body: JSON.stringify(data)}),
  updateTool: (
    id: string,
    patch: {enabled?: boolean; description?: string; output_schema?: Record<string, unknown> | null},
  ) => request<Tool>(`/tools/${id}`, {method: "PATCH", body: JSON.stringify(patch)}),
  agentTools: async (agentId: string) => {
    const url = `/agents/${agentId}/tools?limit=200`;
    const page = await request<Page<AgentTool>>(url);
    while (page.items.length < page.total) {
      const next = await request<Page<AgentTool>>(`${url}&offset=${page.items.length}`);
      if (!next.items.length) break;
      page.items.push(...next.items);
    }
    return page;
  },

  plugins: () => request<Plugin[]>("/tools/plugins"),
  pluginApps: () => request<PluginApp[]>("/tools/plugins/apps"),
  registerPlugin: (name: string, component?: string) =>
    component
      ? request<Tool>(
          `/tools/plugins/${encodeURIComponent(name)}/components/${encodeURIComponent(component)}/register`,
          {method: "POST"},
        )
      : request<Tool>(`/tools/plugins/${encodeURIComponent(name)}/register`, {method: "POST"}),
  /** kind=skill 的插件：把它的 SKILL.md 导进当前租户的技能库。 */
  importPluginSkills: (name: string) =>
    request<{plugin: string; imported: string[]}>(
      `/tools/plugins/${encodeURIComponent(name)}/skills/import`,
      {method: "POST"},
    ),
  /** 某个 Agent 在一个插件上的配置（含清单默认值）。 */
  pluginConfig: (name: string, agentId: string) =>
    request<PluginConfig>(
      `/tools/plugins/${encodeURIComponent(name)}/config?agent_id=${encodeURIComponent(agentId)}`,
    ),
  savePluginConfig: (name: string, agentId: string, config: Record<string, unknown>) =>
    request<PluginConfig>(
      `/tools/plugins/${encodeURIComponent(name)}/config?agent_id=${encodeURIComponent(agentId)}`,
      {method: "PUT", body: JSON.stringify({config})},
    ),
  resetPluginConfig: (name: string, agentId: string) =>
    request<void>(
      `/tools/plugins/${encodeURIComponent(name)}/config?agent_id=${encodeURIComponent(agentId)}`,
      {method: "DELETE"},
    ),
  /** 钩子插件：本租户启用了哪些、宿主上有哪些可用。 */
  pluginHooks: () => request<PluginHookList>("/tools/plugins/hooks"),
  bindPluginHook: (name: string, events?: string[]) =>
    request<PluginHookBinding>(`/tools/plugins/${encodeURIComponent(name)}/hook`, {
      method: "PUT",
      body: JSON.stringify({events}),
    }),
  unbindPluginHook: (name: string) =>
    request<void>(`/tools/plugins/${encodeURIComponent(name)}/hook`, {method: "DELETE"}),
  /** 插件市场：浏览是只读的，安装/上传只有平台超管能做。 */
  marketPlugins: (query?: string) =>
    request<MarketPlugin[]>(`/tools/plugins/market${query ? `?q=${encodeURIComponent(query)}` : ""}`),
  installMarketPlugin: (id: string) =>
    request<MarketPlugin>(`/tools/plugins/market/${encodeURIComponent(id)}/install`, {method: "POST"}),
  /** 升级到市场版本；降级必须显式 allowDowngrade=true。 */
  upgradeMarketPlugin: (id: string, allowDowngrade = false) =>
    request<MarketPlugin>(
      `/tools/plugins/market/${encodeURIComponent(id)}/upgrade?allow_downgrade=${allowDowngrade ? "true" : "false"}`,
      {method: "POST"},
    ),
  uninstallMarketPlugin: (id: string) =>
    request<void>(`/tools/plugins/market/${encodeURIComponent(id)}`, {method: "DELETE"}),
  uploadMarketPackage: async (file: File) => {
    const key = tokenStore.get();
    const body = new FormData();
    body.append("file", file);
    const res = await fetch(
      `${getApiBase()}/tools/plugins/market/upload`,
      authedInit(
        {
          method: "POST",
          body,
        },
        key,
      ),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.json() as Promise<MarketPlugin>;
  },

  /** MCP 服务器：浏览是只读的，装上/卸载只有平台超管能做。 */
  mcpServers: () => request<McpServerList>("/mcp/servers"),
  mcpMarket: () => request<McpMarketList>("/mcp/market"),
  installMcpServer: (name: string) =>
    request<McpServer>(`/mcp/servers/${encodeURIComponent(name)}/install`, {method: "POST"}),
  uninstallMcpServer: (name: string) =>
    request<void>(`/mcp/servers/${encodeURIComponent(name)}`, {method: "DELETE"}),
  /** 上传 zip 形式的 MCP 服务器包到市场目录。投放 ≠ 执行：只是进市场。 */
  uploadMcpPackage: async (file: File) => {
    const key = tokenStore.get();
    const body = new FormData();
    body.append("file", file);
    const res = await fetch(
      `${getApiBase()}/mcp/market/upload`,
      authedInit(
        {
          method: "POST",
          body,
        },
        key,
      ),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.json() as Promise<McpMarketEntry>;
  },
};
