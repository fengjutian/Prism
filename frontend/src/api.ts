import {notifyApprovalResponse, notifyPendingApproval} from "./desktop/approvalNotifications";
import type {
  Connector,
  ConnectorInstance,
  ConnectorTestResult,
  ConnectorSyncResult,
  BackupRun,
  BackupRunPage,
  BackupSchedule,
  RuntimeSettingsEffective,
  RuntimeSettingItem,
  RuntimeSettingsRead,
  DegradationReport,
  SlashCommandSpec,
  SlashExecuteResult,
  AdminApiKeyRow,
  AdminMemberRow,
  AdminOverview,
  AdminTenantRow,
  AdminUserRow,
  Agent,
  AgentRelease,
  AgentRestoreResult,
  AgentTemplateDetail,
  AgentTemplateDefaultsResult,
  AgentTemplateInstantiateResult,
  AgentTemplateList,
  AgentTool,
  AgentVersion,
  AgentVersionDetail,
  ApiKeyRow,
  Approval,
  Artifact,
  ArtifactPreview,
  AuditLog,
  Channel,
  ChannelKind,
  ChannelProbeResult,
  PersonaInstantiateResult,
  PersonaList,
  PersonaPreview,
  AuditVerifyResult,
  BridgeAgentGroup,
  BridgeApprovalGroup,
  BridgeConnection,
  BridgeTestResult,
  BrowserSession,
  Conversation,
  ConversationRestoreResult,
  ConversationVersion,
  ConversationVersionDetail,
  CronJob,
  CrawlFile,
  CrawlJob,
  CrawlJobDetail,
  GitCommit,
  GitDiff,
  GitRepository,
  GitRoots,
  GitStatus,
  GuardrailEvent,
  GuardrailPolicy,
  ConfidentialitySettings,
  FlowReport,
  RetentionPolicies,
  RetentionPolicy,
  SensitivityLevel,
  IndexJob,
  ExpertInstallResult,
  ExpertPackage,
  ExpertPackageDetail,
  ExpertUninstallResult,
  ImpersonationGrant,
  ImpersonationGrantCreated,
  Invitation,
  InvitationCreated,
  KnowledgeBase,
  KnowledgeDocument,
  KnowledgeSearchResponse,
  Me,
  MarketPlugin,
  McpMarketEntry,
  McpMarketList,
  McpServer,
  McpServerList,
  Membership,
  Memory,
  MemoryCandidate,
  MemoryDetail,
  MemoryEpisode,
  MemoryJournalEntry,
  MemoryPolicy,
  MemoryReviewItem,
  MemoryToken,
  Message,
  OcrStatus,
  Page,
  Plugin,
  PluginConfig,
  PluginHookBinding,
  PluginHookList,
  PolicyRule,
  PreferenceRead,
  Profile,
  QuickPrompt,
  QuotaStatus,
  Run,
  RunEvent,
  Secret,
  SemanticCacheStats,
  SendMessageResponse,
  Skill,
  SkillHubEntry,
  SkillPackage,
  AgentAccess,
  Team,
  Tenant,
  TerminalSession,
  TerminalSessionDetail,
  TerminalSessionFile,
  Tool,
  UserGroup,
  UserGroupDetail,
  UsageBreakdown,
  UsageBucket,
  UsageOverview,
  UserRow,
  WorkflowDefinition,
  WorkflowExecutionDetail,
  WorkflowSpecValidation,
  WorkspaceListing,
  WorkspaceChanges,
} from "./types";

import type {ApprovalFlow, CapabilityBlock} from "./types";
import {getApiBase} from "./client/config";

const TOKEN_STORAGE = "agentPlatformAccessToken";

export interface BackupImportResult {
  created: Record<string, number>;
  skipped: Record<string, number>;
}

export interface SearchHit {
  kind: "agent" | "conversation" | "message" | "memory" | "document" | "artifact";
  id: string;
  agent_id: string | null;
  conversation_id: string | null;
  knowledge_base_id: string | null;
  title: string;
  excerpt: string;
}

/**
 * 传输层失败的两种来源：`aborted` 是调用方/页面主动取消，
 * `unreachable` 才是「请求没到达服务端」（连接被拒、DNS、CORS 拦截都会落到这里，
 * 浏览器不把 CORS 失败和连不上区分开）。
 */
export type ApiFailure = "aborted" | "timeout" | "unreachable";

/** 带 HTTP 状态码的错误，便于区分 401（需要重新输入密钥）与其他失败。 */
export interface ToolCatalog {
  id: string;
  name: string;
  description: string;
  is_builtin: boolean;
  tool_names: string[];
}

export class ApiError extends Error {
  readonly status: number;
  /** 仅 status===0（请求没有拿到 HTTP 响应）时有意义。 */
  readonly failure: ApiFailure | "";
  readonly code?: string;
  constructor(message: string, status: number, failure: ApiFailure | "" = "", code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.failure = failure;
    this.code = code;
  }
}

/** fetch 被 abort 时抛的是 DOMException(AbortError)，而不是普通 Error。 */
function isAbortError(error: unknown): boolean {
  return typeof error === "object" && error !== null && (error as {name?: unknown}).name === "AbortError";
}

/**
 * 登录后的 access token（OIDC 签发）只放在当前标签页的 sessionStorage 里，
 * 关掉标签页即失效，避免长期落盘。
 */
export const tokenStore = {
  get(): string {
    return sessionStorage.getItem(TOKEN_STORAGE) ?? "";
  },
  set(value: string): void {
    const trimmed = value.trim();
    if (trimmed) sessionStorage.setItem(TOKEN_STORAGE, trimmed);
    else sessionStorage.removeItem(TOKEN_STORAGE);
  },
};

/**
 * 双提交 token 的客户端一半：读 `csrf_token` cookie。
 *
 * 后端 `app/core/cookie_session.py` 把这个 cookie **故意设成非 HttpOnly**，
 * 就是为了让前端能读出来放进 `X-CSRF-Token` 头。
 *
 * 没有这个 cookie = 服务端没开 cookie 会话 → 一个头都不加（保持既有行为不变）。
 */
export function readCsrfToken(): string {
  if (typeof document === "undefined") return "";
  const hit = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith("csrf_token="));
  if (!hit) return "";
  try {
    return decodeURIComponent(hit.slice("csrf_token=".length));
  } catch {
    return hit.slice("csrf_token=".length);
  }
}

/**
 * 安全方法：不改状态，不需要 CSRF 头。
 *
 * **不要给 GET 加这个头**：自定义头会让跨域 GET 变成「非简单请求」，
 * 浏览器先发 OPTIONS 预检——仓库的 `requestHeaders` 注释里写过同一个坑。
 */
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS", "TRACE"]);

/** 写方法的 CSRF 头。没有 csrf cookie 就没有这个头（服务端没开 cookie 会话）。 */
function csrfHeaders(method: string): Record<string, string> {
  if (SAFE_METHODS.has(method.toUpperCase())) return {};
  const token = readCsrfToken();
  return token ? {"X-CSRF-Token": token} : {};
}

/**
 * 手写 fetch 用的统一初始化：带 cookie、带凭据、带 CSRF 头。
 *
 * `credentials:"include"` 是 cookie 会话的前提——默认的 `same-origin`
 * 在前后端不同源时**不会**带 cookie。
 */
function authedInit(init: RequestInit | undefined, key: string): RequestInit {
  return {
    ...init,
    credentials: "include",
    headers: {
      ...(init?.headers as Record<string, string> | undefined),
      ...(key ? {Authorization: `Bearer ${key}`} : {}),
      ...csrfHeaders(init?.method ?? "GET"),
    },
  };
}

/** 把后端的统一错误信封翻译成可展示的文案，附上 request_id 便于排查。 */
async function readError(res: Response): Promise<{message: string; code?: string}> {
  const text = await res.text();
  try {
    const body = JSON.parse(text);
    const err = body?.error;
    if (typeof err?.message === "string") {
      return {
        message: err.request_id ? `${err.message}（${err.request_id}）` : err.message,
        code: typeof err.code === "string" ? err.code : undefined,
      };
    }
  } catch {
    /* 非 JSON，回退到原文 */
  }
  return {message: text || `HTTP ${res.status}`};
}

async function describeError(res: Response): Promise<string> {
  return (await readError(res)).message;
}

/**
 * 只在真有请求体时才带 Content-Type。
 *
 * 无体的 GET/DELETE 一旦带上这个头就不再是「简单请求」，浏览器会先发 OPTIONS 预检。
 * 桌面客户端的 health 探测是简单请求，所以预检被网关/代理挡掉时会出现
 * 「状态显示已连接、所有接口却都报连不上」——正是这条差异最容易误导人。
 */
function requestHeaders(init: RequestInit | undefined, key: string): Record<string, string> {
  return {
    ...(init?.body != null ? {"Content-Type": "application/json"} : {}),
    ...(key ? {Authorization: `Bearer ${key}`} : {}),
    ...csrfHeaders(init?.method ?? "GET"),
    ...(init?.headers as Record<string, string> | undefined),
  };
}

/**
 * fetch 抛错时浏览器不区分「连不上」与「被 CORS 拦下」，两者都是 TypeError。
 * 用一次 /health 探测把两种情况分开：健康检查通说明进程活着，
 * 健康检查成功只能说明服务可达，错误响应缺少 CORS 头也会触发同样的异常。
 */
async function describeTransportFailure(base: string): Promise<string> {
  if (base.startsWith("/")) return `无法连接服务端（${base}）。请确认后端已启动。`;
  try {
    const res = await fetch(`${new URL(base).origin}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(2000),
    });
    if (res.ok) {
      return `服务端健康检查通过，但浏览器无法读取接口响应（${base}）。请检查服务端错误日志和浏览器网络面板。`;
    }
  } catch {
    /* 探测也失败：确实连不上，走下面那句 */
  }
  return `无法连接服务端（${base}）。请确认后端已启动，且 CORS_ORIGINS 允许当前页面地址。`;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const key = tokenStore.get();
  const base = getApiBase();
  let res: Response;
  try {
    res = await fetch(`${base}${path}`, {
      ...init,
      credentials: "include",
      headers: requestHeaders(init, key),
    });
  } catch (error) {
    if (init?.signal?.reason?.name === "TimeoutError") {
      throw new ApiError("请求超时，请重试。", 0, "timeout");
    }
    // 主动取消不是「后端挂了」，两句文案不能共用：
    // 否则切页/超时也会弹「请确认后端已启动」，把人引到错误的方向。
    if (isAbortError(error)) {
      throw new ApiError("请求已取消（页面已切换或连接超时）", 0, "aborted");
    }
    throw new ApiError(await describeTransportFailure(base), 0, "unreachable");
  }
  try {
    if (!res.ok) {
      const {message, code} = await readError(res);
      throw new ApiError(message, res.status, "", code);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  } catch (error) {
    if (init?.signal?.reason?.name === "TimeoutError") {
      throw new ApiError("请求超时，请重试。", 0, "timeout");
    }
    throw error;
  }
}

/** 头像 blob 缓存：key = agentId:sha，sha 变了自然换 URL。 */
const avatarCache = new Map<string, string>();

async function fetchAgentAvatar(agentId: string, sha: string): Promise<string | null> {
  const key = `${agentId}:${sha}`;
  const cached = avatarCache.get(key);
  if (cached) return cached;
  const token = tokenStore.get();
  const res = await fetch(
    `${getApiBase()}/agents/${encodeURIComponent(agentId)}/avatar`,
    authedInit(undefined, token),
  );
  if (!res.ok) return null;
  const url = URL.createObjectURL(await res.blob());
  avatarCache.set(key, url);
  return url;
}

/** 个人头像：同样走鉴权接口，先 fetch 成 blob URL；按内容 sha 缓存。 */
async function fetchUserAvatar(sha: string): Promise<string | null> {
  const key = `me:${sha}`;
  const cached = avatarCache.get(key);
  if (cached) return cached;
  const token = tokenStore.get();
  const res = await fetch(`${getApiBase()}/me/avatar`, authedInit(undefined, token));
  if (!res.ok) return null;
  const url = URL.createObjectURL(await res.blob());
  avatarCache.set(key, url);
  return url;
}

async function uploadKnowledgeFile<T>(path: string, file: File, fields?: Record<string, string>): Promise<T> {
  const body = new FormData();
  body.append("file", file);
  for (const [key, value] of Object.entries(fields ?? {})) body.append(key, value);
  const res = await fetch(`${getApiBase()}${path}`, authedInit({method: "POST", body}, tokenStore.get()));
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  return res.json() as Promise<T>;
}

export const api = {
  /* ---- 连接器（Connector） ---- */
  /** 连接器目录：随后端版本发布，前端据此渲染卡片与凭证表单。 */
  listConnectors: () => request<{connectors: Connector[]}>("/connectors/catalog").then((r) => r.connectors),
  /** 当前可见的连接：自己的 personal + 本租户的 tenant。 */
  listConnectorInstances: () =>
    request<{instances: ConnectorInstance[]}>("/connector-instances").then((r) => r.instances),
  createConnectorInstance: (data: {
    kind: string;
    name: string;
    scope: string;
    credentials: Record<string, string>;
  }) =>
    request<ConnectorInstance>("/connector-instances", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  updateConnectorAccess: (instanceId: string, data: {allowed_tools: string[]; allowed_agent_ids: string[]}) =>
    request<ConnectorInstance>(`/connector-instances/${encodeURIComponent(instanceId)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteConnectorInstance: (instanceId: string) =>
    request<void>(`/connector-instances/${instanceId}`, {method: "DELETE"}),
  testConnectorInstance: (instanceId: string) =>
    request<ConnectorTestResult>(`/connector-instances/${instanceId}/test`, {method: "POST"}),
  syncConnectorTools: (instanceId: string) =>
    request<ConnectorSyncResult>(`/connector-instances/${instanceId}/sync-tools`, {method: "POST"}),
  /**
   * OAuth 授权地址。
   *
   * 用 `as_json=true` 而不是直接 302：浏览器导航带不了 Authorization 头，
   * 所以先带凭据取 URL，再由调用方 `window.location.assign`。
   */
  startConnectorOAuth: (kind: string, instanceId: string) =>
    request<{url: string; state: string}>(
      `/connectors/${kind}/oauth/start?as_json=true&instance_id=${encodeURIComponent(instanceId)}`,
    ),

  /** 用户名密码登录：返回 `sess_...` 会话令牌。 */
  setupStatus: () =>
    request<{initialized: boolean; auth_enabled: boolean; password_login_available: boolean}>(
      "/setup/status",
    ),
  setupAdmin: (data: {username: string; password: string}) =>
    request<{access_token: string}>("/setup/admin", {method: "POST", body: JSON.stringify(data)}),
  passwordLogin: (data: {username: string; password: string}) =>
    request<{
      access_token: string;
      token_type: string;
      expires_at: string;
    }>("/auth/password/login", {method: "POST", body: JSON.stringify(data)}),
  /** 退出时吊销服务端会话；令牌已失效也返回 204。 */
  passwordLogout: () =>
    request<void>("/auth/password/logout", {
      method: "POST",
    }) /** 登录方式开关：登录页据此决定显示哪些入口。 */,
  authMethods: () =>
    request<{password: boolean; oidc: boolean; oauth: boolean; ldap: boolean}>("/auth/methods"),
  /** 取 OAuth 授权地址（浏览器整页跳转，不走 fetch 跟随）。 */
  startOAuth: (next = "/chat") =>
    request<{authorize_url: string; redirect_uri: string}>(
      `/auth/oauth/start?next=${encodeURIComponent(next)}`,
    ),
  oauthCallback: (code: string, state: string) =>
    request<{
      access_token: string;
      token_type: string;
      expires_at: string;
      next: string;
    }>("/auth/oauth/callback", {method: "POST", body: JSON.stringify({code, state})}),
  ldapLogin: (data: {username: string; password: string}) =>
    request<{
      access_token: string;
      token_type: string;
      expires_at: string;
    }>("/auth/ldap/login", {method: "POST", body: JSON.stringify(data)}),
  searchWorkspace: (query: string) => request<SearchHit[]>(`/search?${new URLSearchParams({q: query})}`),
  agent: (id: string) => request<Agent>(`/agents/${encodeURIComponent(id)}`),
  conversation: (id: string) => request<Conversation>(`/conversations/${encodeURIComponent(id)}`),
  cancelChatRun: (conversationId: string, runId: string) =>
    request<void>(
      `/conversations/${encodeURIComponent(conversationId)}/runs/${encodeURIComponent(runId)}/cancel`,
      {
        method: "POST",
      },
    ),
  importSkill: (markdown: string) =>
    request<Skill>("/skills/import", {
      method: "POST",
      body: JSON.stringify({markdown}),
    }),
  /** SkillHub：技能包（SKILL.md + 资源文件）的本地目录市场。 */
  skillHub: (query?: string) =>
    request<Page<SkillHubEntry>>(`/skill-hub${query ? `?q=${encodeURIComponent(query)}` : ""}`),
  installSkillPackage: (entryId: string) =>
    request<SkillPackage>(`/skill-hub/${encodeURIComponent(entryId)}/install`, {method: "POST"}),
  deleteSkillHubEntry: (entryId: string) =>
    request<void>(`/skill-hub/${encodeURIComponent(entryId)}`, {method: "DELETE"}),
  skillPackages: () => request<Page<SkillPackage>>("/skill-packages"),
  uninstallSkillPackage: (name: string) =>
    request<void>(`/skill-packages/${encodeURIComponent(name)}`, {method: "DELETE"}),
  uploadSkillPackage: async (file: File) => {
    const key = tokenStore.get();
    const body = new FormData();
    body.append("file", file);
    const res = await fetch(
      `${getApiBase()}/skill-hub/upload`,
      authedInit(
        {
          method: "POST",
          body,
        },
        key,
      ),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.json() as Promise<SkillHubEntry>;
  },
  agents: (offset = 0, limit = 50, ensureDefault = false, includeEval = false) =>
    request<Page<Agent>>(
      `/agents?offset=${offset}&limit=${limit}${ensureDefault ? "&ensure_default=true" : ""}${includeEval ? "&include_eval=true" : ""}`,
    ),
  /** 自定义头像：返回可直接塞进 <img src> 的 blob URL；没有头像返回 null。 */
  agentAvatarUrl: (id: string, sha: string) => fetchAgentAvatar(id, sha),
  uploadAgentAvatar: async (id: string, file: File) => {
    const key = tokenStore.get();
    const body = new FormData();
    body.append("file", file);
    const res = await fetch(
      `${getApiBase()}/agents/${encodeURIComponent(id)}/avatar`,
      authedInit(
        {
          method: "PUT",
          body,
        },
        key,
      ),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.json() as Promise<Agent>;
  },
  deleteAgentAvatar: (id: string) =>
    request<void>(`/agents/${encodeURIComponent(id)}/avatar`, {method: "DELETE"}),
  /** 个人资料：只作用于当前登录人（`/me`），任何角色都能改自己的。 */
  profile: () => request<Profile>("/me/profile"),
  updateProfile: (data: {name?: string; email?: string}) =>
    request<Profile>("/me/profile", {method: "PATCH", body: JSON.stringify(data)}),
  userAvatarUrl: (sha: string) => fetchUserAvatar(sha),
  uploadUserAvatar: async (file: File) => {
    const key = tokenStore.get();
    const body = new FormData();
    body.append("file", file);
    const res = await fetch(
      `${getApiBase()}/me/avatar`,
      authedInit(
        {
          method: "PUT",
          body,
        },
        key,
      ),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.json() as Promise<Profile>;
  },
  deleteUserAvatar: () => request<void>("/me/avatar", {method: "DELETE"}),
  /** Agent 模板目录：随代码发布的角色定义。 */
  personas: () => request<PersonaList>("/personas"),
  personaPreview: (code: string) => request<PersonaPreview>(`/personas/${encodeURIComponent(code)}/preview`),
  instantiatePersona: (code: string, data: {name?: string; description?: string; model?: string}) =>
    request<PersonaInstantiateResult>(`/personas/${encodeURIComponent(code)}/instantiate`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  agentTemplates: (locale = "zh", division?: string, q?: string) => {
    const params = new URLSearchParams({locale});
    if (division) params.set("division", division);
    if (q) params.set("q", q);
    return request<AgentTemplateList>(`/agent-templates?${params.toString()}`);
  },
  agentTemplate: (slug: string, locale = "zh") =>
    request<AgentTemplateDetail>(`/agent-templates/${encodeURIComponent(slug)}?locale=${locale}`),
  instantiateAgentTemplate: (
    slug: string,
    data: {
      locale?: string;
      name?: string;
      description?: string;
      model?: string;
      skill_names?: string[];
      secret_names?: string[];
    },
  ) =>
    request<AgentTemplateInstantiateResult>(`/agent-templates/${encodeURIComponent(slug)}/instantiate`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  /** 一键安装模板库里标了 default_expert 的专家；同名已存在的会被服务端跳过。 */
  installDefaultExperts: (locale = "zh") =>
    request<AgentTemplateDefaultsResult>("/agent-templates/install-defaults", {
      method: "POST",
      body: JSON.stringify({locale}),
    }),
  createAgent: (
    data: Pick<Agent, "name" | "description" | "system_prompt" | "default_knowledge_base_ids"> & {
      model?: string;
      skill_names?: string[];
      secret_names?: string[];
      sensitivity_cap?: SensitivityLevel;
    },
  ) => request<Agent>("/agents", {method: "POST", body: JSON.stringify(data)}),
  updateAgent: (
    id: string,
    data: {
      name?: string;
      description?: string | null;
      system_prompt?: string;
      persona_code?: string | null;
      model?: string;
      skill_names?: string[];
      default_knowledge_base_ids?: string[];
      secret_names?: string[];
      welcome_message?: string | null;
      quick_prompts?: QuickPrompt[];
      semantic_cache_enabled?: boolean;
      directory_guard_enabled?: boolean;
      local_directory_access?: Agent["local_directory_access"];
      sensitivity_cap?: SensitivityLevel;
    },
  ) => request<Agent>(`/agents/${encodeURIComponent(id)}`, {method: "PATCH", body: JSON.stringify(data)}),
  agentVersions: (id: string) => request<AgentVersion[]>(`/agents/${encodeURIComponent(id)}/versions`),
  createAgentVersion: (id: string, label: string | null) =>
    request<AgentVersionDetail>(`/agents/${encodeURIComponent(id)}/versions`, {
      method: "POST",
      body: JSON.stringify({label}),
    }),
  restoreAgentVersion: (id: string, versionId: string) =>
    request<AgentRestoreResult>(
      `/agents/${encodeURIComponent(id)}/versions/${encodeURIComponent(versionId)}/restore`,
      {
        method: "POST",
      },
    ),
  agentReleases: (id: string, includeArchived = false) =>
    request<AgentRelease[]>(`/agents/${encodeURIComponent(id)}/releases?include_archived=${includeArchived}`),
  publishAgentRelease: (
    id: string,
    data: {version_id: string; channel: "stable" | "canary"; traffic_percent?: number; label?: string | null},
  ) =>
    request<AgentRelease>(`/agents/${encodeURIComponent(id)}/releases`, {
      method: "POST",
      body: JSON.stringify({traffic_percent: 0, ...data}),
    }),
  updateAgentReleaseTraffic: (id: string, releaseId: string, trafficPercent: number) =>
    request<AgentRelease>(`/agents/${encodeURIComponent(id)}/releases/${encodeURIComponent(releaseId)}`, {
      method: "PATCH",
      body: JSON.stringify({traffic_percent: trafficPercent}),
    }),
  promoteAgentRelease: (id: string, releaseId: string) =>
    request<AgentRelease>(
      `/agents/${encodeURIComponent(id)}/releases/${encodeURIComponent(releaseId)}/promote`,
      {
        method: "POST",
      },
    ),
  archiveAgentRelease: (id: string, releaseId: string) =>
    request<void>(`/agents/${encodeURIComponent(id)}/releases/${encodeURIComponent(releaseId)}`, {
      method: "DELETE",
    }),
  secrets: () => request<Secret[]>("/secrets"),
  createSecret: (data: {name: string; value: string}) =>
    request<Secret>("/secrets", {method: "POST", body: JSON.stringify(data)}),
  deleteSecret: (id: string) => request<void>(`/secrets/${encodeURIComponent(id)}`, {method: "DELETE"}),
  semanticCacheStats: (agentId: string) =>
    request<SemanticCacheStats>(`/agents/${encodeURIComponent(agentId)}/semantic-cache`),
  clearSemanticCache: (agentId: string) =>
    request<void>(`/agents/${encodeURIComponent(agentId)}/semantic-cache`, {method: "DELETE"}),
  guardrailPolicies: () => request<GuardrailPolicy[]>("/guardrails/policies"),
  createGuardrailPolicy: (data: {
    name: string;
    direction: string;
    action: string;
    rules: unknown[];
    enabled?: boolean;
  }) => request<GuardrailPolicy>("/guardrails/policies", {method: "POST", body: JSON.stringify(data)}),
  updateGuardrailPolicy: (
    id: string,
    data: {name?: string; direction?: string; action?: string; rules?: unknown[]; enabled?: boolean},
  ) =>
    request<GuardrailPolicy>(`/guardrails/policies/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteGuardrailPolicy: (id: string) =>
    request<void>(`/guardrails/policies/${encodeURIComponent(id)}`, {method: "DELETE"}),
  guardrailEvents: (limit = 50, direction?: string) =>
    request<{items: GuardrailEvent[]}>(
      `/guardrails/events?limit=${limit}${direction ? `&direction=${direction}` : ""}`,
    ),
  guardrailPresets: () =>
    request<{presets: Record<string, {name: string; pattern: string}[]>}>("/guardrails/presets"),
  /** 数据分级配置（V0.5）。生效来源在 `sources` 里，界面据此提示「环境变量钉死了」。 */
  confidentialitySettings: () => request<ConfidentialitySettings>("/confidentiality/settings"),
  confidentialityFlowReport: (days = 30) => request<FlowReport>(`/confidentiality/flow-report?days=${days}`),
  retentionPolicies: () => request<RetentionPolicies>("/retention/policies"),
  updateRetentionPolicy: (dataClass: string, data: {days: number; enabled: boolean}) =>
    request<RetentionPolicy>(`/retention/policies/${encodeURIComponent(dataClass)}`, {
      method: "PUT",
      body: JSON.stringify(data),
    }),
  updateConfidentialitySettings: (data: {
    enabled?: boolean;
    default_sensitivity?: SensitivityLevel;
    l4_download_enabled?: boolean;
  }) =>
    request<ConfidentialitySettings>("/confidentiality/settings", {
      method: "PUT",
      body: JSON.stringify(data),
    }),
  /** 斜杠命令目录：前端菜单、渠道、CLI 读同一份。 */
  listSlashCommands: () => request<{commands: SlashCommandSpec[]}>("/slash/commands"),
  /** 同 `listSlashCommands`：保留别名，既有调用点不必改。 */
  slashCommands: () => request<{commands: SlashCommandSpec[]}>("/slash/commands"),
  /** 执行服务端斜杠命令（/status、/memory、/compact）。 */
  executeSlashCommand: (command: string, conversationId: string, args = "") =>
    request<SlashExecuteResult>("/slash/execute", {
      method: "POST",
      body: JSON.stringify({command, conversation_id: conversationId, args}),
    }),
  runtimeSettings: () => request<RuntimeSettingsRead>("/runtime-settings"),
  runtimeSettingsEffective: () => request<RuntimeSettingsEffective>("/runtime-settings/effective"),
  /** 部署级降级快照：只读、不联网探测，单个探测失败记为 unknown。 */
  degradations: () => request<DegradationReport>("/operations/degradations"),
  saveRuntimeSetting: (key: string, value: number | boolean | string) =>
    request<RuntimeSettingItem>(`/runtime-settings/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: JSON.stringify({value}),
    }),
  clearRuntimeSetting: (key: string) =>
    request<void>(`/runtime-settings/${encodeURIComponent(key)}`, {method: "DELETE"}),
  channelKinds: () => request<ChannelKind[]>("/channel-kinds"),
  channels: (agentId: string) => request<Channel[]>(`/agents/${encodeURIComponent(agentId)}/channels`),
  createChannel: (
    agentId: string,
    data: {kind: string; name: string; config: Record<string, unknown>; enabled?: boolean},
  ) =>
    request<Channel>(`/agents/${encodeURIComponent(agentId)}/channels`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  updateChannel: (
    agentId: string,
    channelId: string,
    data: {name?: string; config?: Record<string, unknown>; enabled?: boolean},
  ) =>
    request<Channel>(`/agents/${encodeURIComponent(agentId)}/channels/${encodeURIComponent(channelId)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteChannel: (agentId: string, channelId: string) =>
    request<void>(`/agents/${encodeURIComponent(agentId)}/channels/${encodeURIComponent(channelId)}`, {
      method: "DELETE",
    }),
  probeChannel: (agentId: string, channelId: string) =>
    request<ChannelProbeResult>(
      `/agents/${encodeURIComponent(agentId)}/channels/${encodeURIComponent(channelId)}/probe`,
      {
        method: "POST",
      },
    ),
  probeChannelConfig: (
    agentId: string,
    data: {kind: string; config: Record<string, unknown>; channel_id?: string},
  ) =>
    request<ChannelProbeResult>(`/agents/${encodeURIComponent(agentId)}/channels/probe`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  pushChannel: (agentId: string, channelId: string, data: {external_user_id: string; text: string}) =>
    request<void>(
      `/agents/${encodeURIComponent(agentId)}/channels/${encodeURIComponent(channelId)}/messages`,
      {
        method: "POST",
        body: JSON.stringify(data),
      },
    ),
  teams: () => request<Team[]>("/teams"),
  createTeam: (data: {
    name: string;
    description?: string;
    supervisor_agent_id: string;
    members: {agent_id: string; role?: string; description?: string}[];
  }) => request<Team>("/teams", {method: "POST", body: JSON.stringify(data)}),
  updateTeam: (
    id: string,
    data: {
      name?: string;
      description?: string;
      supervisor_agent_id?: string;
      members?: {agent_id: string; role?: string; description?: string}[];
    },
  ) => request<Team>(`/teams/${encodeURIComponent(id)}`, {method: "PATCH", body: JSON.stringify(data)}),
  deleteTeam: (id: string) => request<void>(`/teams/${encodeURIComponent(id)}`, {method: "DELETE"}),
  runTeam: (id: string, message: string, conversationId?: string) =>
    request<SendMessageResponse>(`/teams/${encodeURIComponent(id)}/runs`, {
      method: "POST",
      body: JSON.stringify({message, conversation_id: conversationId}),
    }),
  userGroups: () => request<UserGroup[]>("/user-groups"),
  createUserGroup: (data: {name: string; description?: string}) =>
    request<UserGroupDetail>("/user-groups", {method: "POST", body: JSON.stringify(data)}),
  userGroup: (id: string) => request<UserGroupDetail>(`/user-groups/${encodeURIComponent(id)}`),
  updateUserGroup: (id: string, data: {name?: string; description?: string}) =>
    request<UserGroupDetail>(`/user-groups/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteUserGroup: (id: string) =>
    request<void>(`/user-groups/${encodeURIComponent(id)}`, {method: "DELETE"}),
  replaceUserGroupMembers: (id: string, userIds: string[]) =>
    request<UserGroupDetail>(`/user-groups/${encodeURIComponent(id)}/members`, {
      method: "PUT",
      body: JSON.stringify({user_ids: userIds}),
    }),
  agentAccess: (agentId: string) => request<AgentAccess>(`/agents/${encodeURIComponent(agentId)}/access`),
  replaceAgentAccess: (agentId: string, grants: {group_id: string; permission: string}[]) =>
    request<AgentAccess>(`/agents/${encodeURIComponent(agentId)}/access`, {
      method: "PUT",
      body: JSON.stringify({grants}),
    }),
  apiKeys: (offset = 0, limit = 100) => request<Page<ApiKeyRow>>(`/api-keys?offset=${offset}&limit=${limit}`),
  createApiKey: (data: {name: string; role: string}) =>
    request<ApiKeyRow & {api_key: string}>("/api-keys", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  setApiKeyEnabled: (id: string, enabled: boolean) =>
    request<ApiKeyRow>(`/api-keys/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({enabled}),
    }),
  skills: (offset: number, limit: number) => request<Page<Skill>>(`/skills?offset=${offset}&limit=${limit}`),
  setSkillEnabled: (id: string, enabled: boolean) =>
    request<Skill>(`/skills/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({enabled}),
    }),
  setAgentSkills: (id: string, skill_names: string[]) =>
    request<Agent>(`/agents/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({skill_names}),
    }),
  conversations: (id: string) => request<Page<Conversation>>(`/agents/${id}/conversations`),
  createConversation: (
    id: string,
    mode?: "ask" | "plan" | "craft",
    options?: {
      model?: string;
      knowledge_base_ids?: string[];
      knowledge_filters?: import("./types").KnowledgeDocumentMetadata;
    },
  ) =>
    request<Conversation>(`/agents/${id}/conversations`, {
      method: "POST",
      body: JSON.stringify({
        title: "New conversation",
        mode,
        // 新建会话时就把模型/知识库带上，省掉「创建后再 PATCH」的两次往返
        ...(options?.model ? {model: options.model} : {}),
        ...(options?.knowledge_base_ids?.length ? {knowledge_base_ids: options.knowledge_base_ids} : {}),
        ...(options?.knowledge_filters ? {knowledge_filters: options.knowledge_filters} : {}),
      }),
    }),
  messages: (id: string) => request<Page<Message>>(`/conversations/${id}/messages`),
  conversationVersions: (id: string) =>
    request<{items: ConversationVersion[]}>(`/conversations/${encodeURIComponent(id)}/versions`),
  conversationVersion: (id: string, version: number) =>
    request<ConversationVersionDetail>(`/conversations/${encodeURIComponent(id)}/versions/${version}`),
  createConversationVersion: (id: string, label?: string) =>
    request<ConversationVersion>(`/conversations/${encodeURIComponent(id)}/versions`, {
      method: "POST",
      body: JSON.stringify({label: label || null}),
    }),
  restoreConversationVersion: (id: string, version: number) =>
    request<ConversationRestoreResult>(
      `/conversations/${encodeURIComponent(id)}/versions/${version}/restore`,
      {method: "POST"},
    ),
  forkConversation: (id: string, upToMessageId?: string) =>
    request<{conversation: Conversation; messages: number}>(`/conversations/${id}/fork`, {
      method: "POST",
      body: JSON.stringify(upToMessageId ? {up_to_message_id: upToMessageId} : {}),
    }),
  updateConversation: (
    id: string,
    patch: {
      title?: string;
      mode?: string;
      model?: string;
      knowledge_base_ids?: string[];
      knowledge_filters?: import("./types").KnowledgeDocumentMetadata;
    },
  ) => request<Conversation>(`/conversations/${id}`, {method: "PATCH", body: JSON.stringify(patch)}),
  deleteConversation: (id: string) => request<void>(`/conversations/${id}`, {method: "DELETE"}),
  deleteAssistantMessage: (conversationId: string, messageId: string) =>
    request<void>(
      `/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}`,
      {
        method: "DELETE",
      },
    ),
  sendMessage: (id: string, content: string) =>
    request<SendMessageResponse>(`/conversations/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({content}),
    }),

  me: () => request<Me>("/me"),
  discoverModels: () => request<{models: string[]}>("/models/discovery"),
  searchOnlineSkills: (query: string, page: number) =>
    request<{
      skills: {slug: string; name: string; description: string | null; version: string | null}[];
      total: number;
    }>(`/skillhub-online?q=${encodeURIComponent(query)}&page=${page}`),
  installOnlineSkill: (slug: string, version: string) =>
    request<SkillPackage>("/skillhub-online/install", {
      method: "POST",
      body: JSON.stringify({slug, version}),
    }),
  enabledModels: () => request<{models: string[]}>("/models/enabled"),
  localModelProviders: (signal?: AbortSignal) =>
    request<import("./types").LocalModelProvider[]>("/models/providers", {signal}),
  /** 提供商预设清单（只读，不含任何凭据）：填表时的建议值。 */
  modelPresets: (signal?: AbortSignal) =>
    request<import("./types").ProviderPreset[]>("/models/presets", {signal}),
  saveModelProvider: (
    id: string,
    data: {
      name: string;
      base_url: string;
      api_key?: string;
      enabled: boolean;
      models: string[];
      capabilities?: CapabilityBlock;
    },
  ) =>
    request<import("./types").LocalModelProvider>(`/models/providers/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(data),
    }),
  testModelProvider: (id: string) =>
    request<{models: string[]}>(`/models/providers/${encodeURIComponent(id)}/test`, {method: "POST"}),
  /** 版本信息：含 ws_enabled（部署属性），前端据此决定聊天走 WS 还是 SSE。 */
  checkUpdate: () =>
    request<{
      checked: boolean;
      update_available: boolean | null;
      current_version: string;
      latest_version: string | null;
      message: string;
    }>("/version/update"),
  version: () =>
    request<{
      version: string;
      commit: string;
      build_time: string;
      api_version: string;
      source: string;
      ws_enabled: boolean;
    }>("/version"),
  /** 新建 Agent 的默认模型（`source` 说明它来自目录设置还是 MODEL_NAME）。 */
  defaultModel: () => request<{model: string; source: "catalog" | "env" | "unset"}>("/models/default"),
  saveDefaultModel: (model: string) =>
    request<{model: string; source: "catalog" | "env" | "unset"}>("/models/default", {
      method: "PUT",
      body: JSON.stringify({model}),
    }),

  toolCatalogs: () => request<{items: ToolCatalog[]}>("/tool-catalogs").then(({items}) => items),
  createToolCatalog: (data: {name: string; tool_names: string[]}) =>
    request<ToolCatalog>("/tool-catalogs", {method: "POST", body: JSON.stringify(data)}),
  applyToolCatalog: (id: string, agentId: string) =>
    request<{tool_names: string[]}>(`/tool-catalogs/${encodeURIComponent(id)}/apply`, {
      method: "POST",
      body: JSON.stringify({agent_id: agentId}),
    }),
  deleteToolCatalog: (id: string) =>
    request<void>(`/tool-catalogs/${encodeURIComponent(id)}`, {method: "DELETE"}),
  suggestSensitivity: (name: string, text: string) =>
    request<{level: SensitivityLevel; reasons: string[]; matched: boolean}>("/confidentiality/suggest", {
      method: "POST",
      body: JSON.stringify({name, text}),
    }),
  tools: (offset = 0, limit = 50, category = "") =>
    request<Page<Tool>>(
      `/tools?offset=${offset}&limit=${limit}${category ? `&category=${encodeURIComponent(category)}` : ""}`,
    ),
  createTool: (data: {
    name: string;
    description?: string;
    input_schema?: Record<string, unknown>;
    execution_type?: "builtin" | "mcp" | "executor";
    config?: Record<string, unknown>;
  }) => request<Tool>("/tools", {method: "POST", body: JSON.stringify(data)}),
  updateTool: (id: string, patch: {enabled?: boolean; description?: string}) =>
    request<Tool>(`/tools/${id}`, {method: "PATCH", body: JSON.stringify(patch)}),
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
  registerPlugin: (name: string) =>
    request<Tool>(`/tools/plugins/${encodeURIComponent(name)}/register`, {method: "POST"}),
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

  /** 当前租户里的人：同一个人名下的多把密钥在这里只出现一次。 */
  users: () => request<UserRow[]>("/users"),
  /** 手工建一个人，之后可以把多把密钥绑到他名下。 */
  createUser: (data: {display_name: string; subject?: string}) =>
    request<UserRow>("/users", {method: "POST", body: JSON.stringify(data)}),

  /** 偏好：按身份存，换设备登录也会跟着走。 */
  preferences: () => request<PreferenceRead>("/preferences"),
  savePreferences: (preferences: Record<string, unknown>) =>
    request<PreferenceRead>("/preferences", {method: "PUT", body: JSON.stringify({preferences})}),
  deletePreference: (key: string) =>
    request<PreferenceRead>(`/preferences/${encodeURIComponent(key)}`, {method: "DELETE"}),

  /** 管理员后台：全部跨租户，服务端只放平台超管过。 */
  adminOverview: () => request<AdminOverview>("/admin/overview"),
  adminTenants: () => request<AdminTenantRow[]>("/admin/tenants"),
  adminMembers: (tenantId: string) =>
    request<AdminMemberRow[]>(`/admin/tenants/${encodeURIComponent(tenantId)}/members`),
  adminTenantKeys: (tenantId: string) =>
    request<AdminApiKeyRow[]>(`/admin/tenants/${encodeURIComponent(tenantId)}/api-keys`),
  /** 某个租户里的人及其名下密钥（按人的视角）。 */
  adminTenantUsers: (tenantId: string) =>
    request<AdminUserRow[]>(`/admin/tenants/${encodeURIComponent(tenantId)}/users`),
  /** 把某把密钥改绑到该租户里的某个人。偏好跟着人走。 */
  rebindApiKeyUser: (tenantId: string, keyId: string, userId: string) =>
    request<AdminApiKeyRow>(
      `/admin/tenants/${encodeURIComponent(tenantId)}/api-keys/${encodeURIComponent(keyId)}`,
      {
        method: "PATCH",
        body: JSON.stringify({user_id: userId}),
      },
    ),
  setTenantStatus: (tenantId: string, status: "active" | "disabled") =>
    request<AdminTenantRow>(`/admin/tenants/${encodeURIComponent(tenantId)}`, {
      method: "PATCH",
      body: JSON.stringify({status}),
    }),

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

  policyRules: (agentId: string) =>
    request<Page<PolicyRule>>(`/policy-rules?agent_id=${encodeURIComponent(agentId)}`),
  createPolicyRule: (data: {
    agent_id: string | null;
    tool_name: string;
    effect: "allow" | "deny";
    priority?: number;
  }) => request<PolicyRule>("/policy-rules", {method: "POST", body: JSON.stringify(data)}),

  /**
   * 审计列表。action/resource/actor 都是**前缀**匹配，run_id 精确匹配；
   * 服务端会转义 `%` 与 `_`，所以筛 `%` 不会变成「匹配所有」。
   */
  auditLogs: (
    query?: number | {limit?: number; action?: string; resource?: string; actor?: string; offset?: number},
  ) => {
    const params = new URLSearchParams();
    if (typeof query === "number") params.set("limit", String(query));
    else if (query) {
      if (query.limit !== undefined) params.set("limit", String(query.limit));
      if (query.offset !== undefined) params.set("offset", String(query.offset));
      if (query.action) params.set("action", query.action);
      if (query.resource) params.set("resource", query.resource);
      if (query.actor) params.set("actor", query.actor);
    }
    return request<Page<AuditLog>>(`/audit-logs?${params.toString()}`);
  },
  /** 本租户已出现过的动作清单（由数据生成，不是硬编码常量）。 */
  auditActions: () => request<string[]>("/audit-logs/actions"),
  /** 校验审计哈希链，指出首个断裂点。 */
  verifyAudit: () => request<AuditVerifyResult>("/audit-logs/verify"),

  /**
   * 运行列表：筛选与分页都走服务端。
   *
   * `q` 同时按运行 id 与会话 id 做**前缀**匹配（服务端会转义 LIKE 通配符），
   * 和 `agent_id` / `status` 是「与」的关系。`limit` 默认 20，与服务端的
   * 分页信封一起用：`total` 是筛选后的总数，不是当前页条数。
   */
  runs: (
    query?:
      | string
      | {
          limit?: number;
          offset?: number;
          agent_id?: string;
          status?: string;
          conversation_id?: string;
          q?: string;
        },
  ) => {
    const params = new URLSearchParams();
    if (typeof query === "string") {
      if (query) params.set("agent_id", query);
    } else if (query) {
      if (query.limit !== undefined) params.set("limit", String(query.limit));
      if (query.offset) params.set("offset", String(query.offset));
      if (query.agent_id) params.set("agent_id", query.agent_id);
      if (query.status) params.set("status", query.status);
      if (query.conversation_id) params.set("conversation_id", query.conversation_id);
      if (query.q?.trim()) params.set("q", query.q.trim());
    }
    if (!params.has("limit")) params.set("limit", "20");
    return request<Page<Run>>(`/runs?${params.toString()}`);
  },
  runEvents: (runId: string, query?: {limit?: number; offset?: number}) => {
    const params = new URLSearchParams();
    params.set("limit", String(query?.limit ?? 100));
    if (query?.offset) params.set("offset", String(query.offset));
    return request<Page<RunEvent>>(`/runs/${runId}/events?${params.toString()}`);
  },

  currentTenant: (signal?: AbortSignal) => request<Tenant>("/tenants/current", {signal}),
  createTenant: (data: {id: string; name: string}) =>
    request<Tenant>("/tenants", {method: "POST", body: JSON.stringify(data)}),
  memberships: (limit = 100, signal?: AbortSignal) =>
    request<Page<Membership>>(`/memberships?limit=${limit}`, {signal}),
  addMembership: (data: {subject: string; role: string}) =>
    request<Membership>("/memberships", {method: "POST", body: JSON.stringify(data)}),
  updateMembership: (id: string, role: string) =>
    request<Membership>(`/memberships/${id}`, {method: "PATCH", body: JSON.stringify({role})}),
  removeMembership: (id: string) => request<void>(`/memberships/${id}`, {method: "DELETE"}),
  invitations: () => request<Page<Invitation>>("/invitations"),
  impersonationGrants: () => request<ImpersonationGrant[]>("/impersonation/grants"),
  terminalCommands: () =>
    request<{
      commands: {name: string; description: string}[];
      allowed_commands: string[];
      max_timeout_seconds: number;
      max_command_chars: number;
      sessions_enabled: boolean;
      /** 实际执行后端：executor（容器隔离）或 host（宿主直跑，非隔离）。 */
      backend: "executor" | "host";
    }>("/terminal/commands"),
  terminalExec: (command: string, timeoutSeconds?: number) =>
    request<{
      command: string;
      status: string;
      exit_code: number | null;
      stdout: string;
      stderr: string;
      stdout_truncated: boolean;
      stderr_truncated: boolean;
      duration_ms: number;
      image: string;
    }>("/terminal/exec", {
      method: "POST",
      body: JSON.stringify({
        command,
        timeout_seconds: timeoutSeconds ?? null,
      }),
    }),
  terminalCreateSession: () => request<TerminalSession>("/terminal/sessions", {method: "POST"}),
  terminalSessions: () => request<{sessions: TerminalSession[]}>("/terminal/sessions"),
  terminalSession: (id: string) =>
    request<TerminalSessionDetail>(`/terminal/sessions/${encodeURIComponent(id)}`),
  terminalSessionExec: (id: string, command: string, timeoutSeconds?: number) =>
    request<{
      session_id: string;
      command: string;
      cwd: string;
      status: string;
      exit_code: number | null;
      stdout: string;
      stderr: string;
      stdout_truncated: boolean;
      stderr_truncated: boolean;
      duration_ms: number;
      image: string;
    }>(`/terminal/sessions/${encodeURIComponent(id)}/exec`, {
      method: "POST",
      body: JSON.stringify({
        command,
        timeout_seconds: timeoutSeconds ?? null,
      }),
    }),
  terminalSessionFiles: (id: string) =>
    request<{
      session_id: string;
      files: TerminalSessionFile[];
    }>(`/terminal/sessions/${encodeURIComponent(id)}/files`),
  terminalCloseSession: (id: string) =>
    request<void>(`/terminal/sessions/${encodeURIComponent(id)}`, {method: "DELETE"}),
  expertPackages: () => request<ExpertPackage[]>("/expert-packages"),
  expertPackage: (name: string) =>
    request<ExpertPackageDetail>(`/expert-packages/${encodeURIComponent(name)}`),
  installExpertPackage: (name: string, version?: string) =>
    request<ExpertInstallResult>(`/expert-packages/${encodeURIComponent(name)}/install`, {
      method: "POST",
      body: JSON.stringify({version: version || null}),
    }),
  uninstallExpertPackage: (name: string) =>
    request<ExpertUninstallResult>(`/expert-packages/${encodeURIComponent(name)}/uninstall`, {
      method: "POST",
    }),
  createImpersonationGrant: (data: {
    tenant_id: string;
    reason: string;
    mode?: string;
    ttl_minutes?: number;
    target_user?: string;
  }) =>
    request<ImpersonationGrantCreated>("/impersonation/grants", {method: "POST", body: JSON.stringify(data)}),
  revokeImpersonationGrant: (id: string) =>
    request<ImpersonationGrant>(`/impersonation/grants/${encodeURIComponent(id)}/revoke`, {method: "POST"}),
  endImpersonation: () => request<{ended: boolean}>("/impersonation/end", {method: "POST"}),
  createInvitation: (data: {email: string; role: string; provider?: string; expires_in_hours?: number}) =>
    request<InvitationCreated>("/invitations", {method: "POST", body: JSON.stringify(data)}),
  revokeInvitation: (id: string) =>
    request<void>(`/invitations/${encodeURIComponent(id)}/revoke`, {method: "POST"}),
  acceptInvitation: (token: string) =>
    request<{membership_id: string; tenant_id: string; subject: string; role: string}>(
      "/invitations/accept",
      {method: "POST", body: JSON.stringify({token})},
    ),

  memories: (q?: string, limit = 20, offset = 0, agentId?: string) => {
    const params = new URLSearchParams({limit: String(limit), offset: String(offset)});
    if (q) params.set("q", q);
    if (agentId) params.set("agent_id", agentId);
    return request<Page<Memory>>(`/memories?${params.toString()}`);
  },
  memory: (id: string) => request<Memory>(`/memories/${encodeURIComponent(id)}`),
  createMemory: (data: {content: string; tags?: string[]; agent_id?: string}) =>
    request<Memory>("/memories", {method: "POST", body: JSON.stringify(data)}),
  deleteMemory: (id: string) => request<void>(`/memories/${id}`, {method: "DELETE"}),
  memoryTokens: () => request<MemoryToken[]>("/memories/tokens"),
  createMemoryToken: (data: {label: string; read_only: boolean}) =>
    request<MemoryToken & {token: string}>("/memories/tokens", {method: "POST", body: JSON.stringify(data)}),
  revokeMemoryToken: (id: string) =>
    request<void>(`/memories/tokens/${encodeURIComponent(id)}`, {method: "DELETE"}),
  memoryEpisodes: (agentId: string, limit = 20) =>
    request<{items: MemoryEpisode[]; total: number}>(
      `/memories/episodes?agent_id=${encodeURIComponent(agentId)}&limit=${limit}`,
    ),
  memoryJournal: (agentId: string, limit = 20) =>
    request<{items: MemoryJournalEntry[]; total: number}>(
      `/memories/journal?agent_id=${encodeURIComponent(agentId)}&limit=${limit}`,
    ),
  memoryDetail: (id: string) => request<MemoryDetail>(`/memories/${encodeURIComponent(id)}/detail`),
  memoryReview: (agentId: string) =>
    request<{items: MemoryReviewItem[]}>(`/agents/${encodeURIComponent(agentId)}/memory-review`),
  memoryPolicy: (agentId: string) =>
    request<MemoryPolicy>(`/agents/${encodeURIComponent(agentId)}/memory-policy`),
  saveMemoryPolicy: (agentId: string, policy: MemoryPolicy) =>
    request<MemoryPolicy>(`/agents/${encodeURIComponent(agentId)}/memory-policy`, {
      method: "PUT",
      body: JSON.stringify(policy),
    }),
  memoryStats: (agentId?: string) =>
    request<{atoms: number; candidates: number; raw_events: number; episodes: number}>(
      `/memories/stats${agentId ? `?agent_id=${encodeURIComponent(agentId)}` : ""}`,
    ),
  distillMemories: (conversationId: string) =>
    request<Memory[]>(`/conversations/${encodeURIComponent(conversationId)}/memories/distill`, {
      method: "POST",
    }),
  memoryCandidates: (agentId: string, status = "pending") =>
    request<MemoryCandidate[]>(
      `/memories/candidates?agent_id=${encodeURIComponent(agentId)}&status=${status}`,
    ),
  promoteMemoryCandidate: (agentId: string, id: string) =>
    request<{promoted: number; merged: number}>(
      `/memories/candidates/${encodeURIComponent(id)}/promote?agent_id=${encodeURIComponent(agentId)}`,
      {method: "POST"},
    ),
  rejectMemoryCandidate: (agentId: string, id: string) =>
    request<{status: string}>(
      `/memories/candidates/${encodeURIComponent(id)}/reject?agent_id=${encodeURIComponent(agentId)}`,
      {method: "POST"},
    ),

  approvals: (status = "pending", conversationId?: string) => {
    const query = new URLSearchParams({status});
    if (conversationId) query.set("conversation_id", conversationId);
    return request<Page<Approval>>(`/approvals?${query}`);
  },
  approval: (id: string) => request<Approval>(`/approvals/${id}`),
  approve: (id: string, reason?: string) =>
    request<SendMessageResponse | {status: string}>(`/approvals/${id}/approve`, {
      method: "POST",
      body: JSON.stringify({reason}),
    }).then(notifyApprovalResponse),
  reject: (id: string, reason?: string) =>
    request<SendMessageResponse | {status: string}>(`/approvals/${id}/reject`, {
      method: "POST",
      body: JSON.stringify({reason}),
    }).then(notifyApprovalResponse),
  /** 回答 ask_user_question：答案作为那次工具调用的结果回灌，不执行工具本体。 */
  answerApproval: (id: string, answers: {question: string; answer: string}[]) =>
    request<SendMessageResponse | {status: string}>(`/approvals/${id}/answer`, {
      method: "POST",
      body: JSON.stringify({answers}),
    }).then(notifyApprovalResponse),
  approvalFlows: () => request<ApprovalFlow[]>("/approval-flows"),
  createApprovalFlow: (data: {
    name: string;
    description?: string | null;
    steps: {title: string; required_roles: string[]; required_user_ids: string[]}[];
  }) => request<ApprovalFlow>("/approval-flows", {method: "POST", body: JSON.stringify(data)}),
  updateApprovalFlow: (
    id: string,
    patch: {
      name?: string;
      description?: string | null;
      enabled?: boolean;
      steps?: {title: string; required_roles: string[]; required_user_ids: string[]}[];
    },
  ) => request<ApprovalFlow>(`/approval-flows/${id}`, {method: "PATCH", body: JSON.stringify(patch)}),
  deleteApprovalFlow: (id: string) => request<void>(`/approval-flows/${id}`, {method: "DELETE"}),

  crawlJobs: (limit = 20, offset = 0) =>
    request<Page<CrawlJob>>(`/crawler/jobs?limit=${limit}&offset=${offset}`),
  crawlJob: (id: string) => request<CrawlJobDetail>(`/crawler/jobs/${encodeURIComponent(id)}`),
  createCrawlJob: (data: {
    urls: string[];
    max_depth: number;
    max_pages: number;
    delay_seconds: number;
    same_origin: boolean;
    respect_robots: boolean;
  }) => request<CrawlJob>("/crawler/jobs", {method: "POST", body: JSON.stringify(data)}),
  cancelCrawlJob: (id: string) =>
    request<CrawlJob>(`/crawler/jobs/${encodeURIComponent(id)}/cancel`, {method: "POST"}),
  crawlFiles: (id: string) => request<CrawlFile[]>(`/crawler/jobs/${encodeURIComponent(id)}/files`),

  cronJobs: (agentId: string) => request<Page<CronJob>>(`/agents/${agentId}/cron`),
  createCronJob: (agentId: string, data: {name: string; prompt: string; schedule: string}) =>
    request<CronJob>(`/agents/${agentId}/cron`, {method: "POST", body: JSON.stringify(data)}),
  updateCronJob: (id: string, patch: {enabled?: boolean; schedule?: string}) =>
    request<CronJob>(`/cron/${id}`, {method: "PATCH", body: JSON.stringify(patch)}),
  deleteCronJob: (id: string) => request<void>(`/cron/${id}`, {method: "DELETE"}),
  runCronJobNow: (id: string) => request<CronJob>(`/cron/${id}/run-now`, {method: "POST"}),

  /** 工作流定义与执行。定义是声明，执行是实例，两个路径刻意分开。 */
  workflowDefinitions: () => request<Page<WorkflowDefinition>>("/workflow-definitions?limit=100"),
  createWorkflowDefinition: (data: {
    name: string;
    description?: string | null;
    spec: Record<string, unknown>;
    enabled?: boolean;
  }) => request<WorkflowDefinition>("/workflow-definitions", {method: "POST", body: JSON.stringify(data)}),
  updateWorkflowDefinition: (id: string, patch: Record<string, unknown>) =>
    request<WorkflowDefinition>(`/workflow-definitions/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteWorkflowDefinition: (id: string) => request<void>(`/workflow-definitions/${id}`, {method: "DELETE"}),
  validateWorkflowSpec: (spec: Record<string, unknown>) =>
    request<WorkflowSpecValidation>("/workflow-specs/validate", {
      method: "POST",
      body: JSON.stringify({spec}),
    }),
  workflowDiagram: (id: string) => request<{mermaid: string}>(`/workflow-definitions/${id}/diagram`),
  runWorkflow: (id: string, input: Record<string, unknown>) =>
    request<WorkflowExecutionDetail>(`/workflow-definitions/${id}/runs`, {
      method: "POST",
      body: JSON.stringify({input}),
    }),
  workflowExecutions: (workflowId?: string) =>
    request<Page<WorkflowExecutionDetail>>(
      `/workflow-executions?limit=50${workflowId ? `&workflow_id=${encodeURIComponent(workflowId)}` : ""}`,
    ),
  workflowExecution: (id: string) => request<WorkflowExecutionDetail>(`/workflow-executions/${id}`),
  resumeWorkflowExecution: (id: string) =>
    request<WorkflowExecutionDetail>(`/workflow-executions/${id}/resume`, {method: "POST"}),
  approveWorkflowExecution: (id: string, data: {approved: boolean; reason?: string; token?: string}) =>
    request<WorkflowExecutionDetail>(`/workflow-executions/${id}/approve`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  submitWorkflowForm: (id: string, data: {values: Record<string, unknown>; token?: string}) =>
    request<WorkflowExecutionDetail>(`/workflow-executions/${id}/form`, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  knowledgeBases: () => request<Page<KnowledgeBase>>("/knowledge-bases"),
  knowledgeBase: (id: string) => request<KnowledgeBase>(`/knowledge-bases/${encodeURIComponent(id)}`),
  createKnowledgeBase: (data: {name: string; description?: string; allowed_agent_ids?: string[]}) =>
    request<KnowledgeBase>("/knowledge-bases", {method: "POST", body: JSON.stringify(data)}),
  updateKnowledgeBase: (
    id: string,
    data: {name: string; description: string; allowed_agent_ids?: string[]},
  ) =>
    request<KnowledgeBase>(`/knowledge-bases/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteKnowledgeBase: (id: string) => request<void>(`/knowledge-bases/${id}`, {method: "DELETE"}),
  knowledgeDocuments: (baseId: string, failedOnly = false, folder?: string, offset = 0) => {
    const params = new URLSearchParams();
    if (failedOnly) params.set("failed_only", "true");
    if (folder !== undefined) params.set("folder", folder);
    if (offset) params.set("offset", String(offset));
    return request<Page<KnowledgeDocument>>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents${params.size ? `?${params}` : ""}`,
    );
  },
  knowledgeFolders: (baseId: string, folder: string) =>
    request<import("./types").KnowledgeFolder[]>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folders?folder=${encodeURIComponent(folder)}`,
    ),
  knowledgeFolderSyncEntries: (baseId: string, sourceKey: string, offset: number) =>
    request<Page<import("./types").KnowledgeFolderSyncEntry>>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folder-sync/${encodeURIComponent(sourceKey)}?offset=${offset}`,
    ),
  syncKnowledgeFolderFile: (
    baseId: string,
    sourceKey: string,
    relativePath: string,
    parentFolder: string,
    file: File,
  ) =>
    uploadKnowledgeFile<{document_id: string; status: "queued" | "unchanged"}>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folder-sync/${encodeURIComponent(sourceKey)}/files`,
      file,
      {relative_path: relativePath, parent_folder: parentFolder},
    ),
  removeKnowledgeFolderSyncFile: (
    baseId: string,
    sourceKey: string,
    entry: import("./types").KnowledgeFolderSyncEntry,
  ) =>
    request<void>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folder-sync/${encodeURIComponent(sourceKey)}/files/${encodeURIComponent(entry.id)}?digest=${encodeURIComponent(entry.sync_digest)}`,
      {method: "DELETE"},
    ),
  createKnowledgeFolder: (baseId: string, folderPath: string) =>
    request<import("./types").KnowledgeFolder>(`/knowledge-bases/${encodeURIComponent(baseId)}/folders`, {
      method: "POST",
      body: JSON.stringify({folder_path: folderPath}),
    }),
  moveKnowledgeDocument: (baseId: string, id: string, folderPath: string) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/folder`,
      {method: "PATCH", body: JSON.stringify({folder_path: folderPath})},
    ),
  renameKnowledgeDocument: (baseId: string, id: string, name: string) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/name`,
      {method: "PATCH", body: JSON.stringify({name})},
    ),
  knowledgeDocumentText: (baseId: string, id: string, signal?: AbortSignal) =>
    request<import("./types").KnowledgeDocumentText>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/text`,
      {signal},
    ),
  updateKnowledgeDocumentText: (baseId: string, id: string, content: string, revision: string) =>
    request<IndexJob>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/text`,
      {method: "PUT", body: JSON.stringify({content, revision})},
    ),
  knowledgePassages: (baseId: string, documentId: string, seq: number, chunkId?: string) =>
    request<import("./types").KnowledgePassage[]>(
      `/knowledge-bases/${baseId}/documents/${documentId}/passages/${seq}${chunkId ? `?chunk_id=${encodeURIComponent(chunkId)}` : ""}`,
    ),
  knowledgeDocumentChunks: (
    baseId: string,
    documentId: string,
    offset: number,
    limit: number,
    signal?: AbortSignal,
  ) =>
    request<Page<import("./types").KnowledgeChunk>>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(documentId)}/chunks?offset=${offset}&limit=${limit}`,
      {signal},
    ),
  correctKnowledgeChunk: (baseId: string, documentId: string, chunkId: string, text: string) =>
    request<import("./types").KnowledgeChunk>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(documentId)}/chunks/${encodeURIComponent(chunkId)}`,
      {method: "PATCH", body: JSON.stringify({text})},
    ),
  knowledgeDocument: (baseId: string, id: string) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}`,
    ),
  uploadKnowledgeDocument: (baseId: string, file: File, folderPath?: string) =>
    uploadKnowledgeFile<KnowledgeDocument>(
      `/knowledge-bases/${baseId}/documents/upload`,
      file,
      folderPath ? {folder_path: folderPath} : undefined,
    ),
  replaceKnowledgeDocument: (baseId: string, id: string, file: File) =>
    uploadKnowledgeFile<IndexJob>(
      `/knowledge-bases/${baseId}/documents/${encodeURIComponent(id)}/replace`,
      file,
    ),

  addKnowledgeDocument: (baseId: string, data: {name: string; content: string; folder_path?: string}) =>
    request<KnowledgeDocument>(`/knowledge-bases/${baseId}/documents`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  /** 重新排队索引：失败的任务用同一份原件重试，已成功的用现有文本重新切块。 */
  reindexKnowledgeDocument: (baseId: string, id: string) =>
    request<IndexJob>(`/knowledge-bases/${baseId}/documents/${encodeURIComponent(id)}/reindex`, {
      method: "POST",
    }),
  reindexKnowledgeBase: (baseId: string) =>
    request<{embedding_model: string; chunk_count: number}>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/reindex`,
      {method: "POST"},
    ),
  knowledgeOriginal: async (baseId: string, id: string, filename: string, signal: AbortSignal) => {
    const path = `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/original?preview=true`;
    const res = await fetch(`${getApiBase()}${path}`, authedInit({signal}, tokenStore.get()));
    if (res.status === 404) return null;
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    const disposition = res.headers.get("Content-Disposition") ?? "";
    const encoded = /filename\*=utf-8''([^;]+)/i.exec(disposition)?.[1];
    const quoted = /filename="([^"]+)"/i.exec(disposition)?.[1];
    return {blob: await res.blob(), filename: encoded ? decodeURIComponent(encoded) : (quoted ?? filename)};
  },
  knowledgeIndexJobs: (baseId: string) => request<Page<IndexJob>>(`/knowledge-bases/${baseId}/index-jobs`),
  ocrStatus: () => request<OcrStatus>("/knowledge-ocr-status"),
  deleteKnowledgeDocument: (baseId: string, id: string) =>
    request<void>(`/knowledge-bases/${baseId}/documents/${id}`, {method: "DELETE"}),
  updateKnowledgeDocumentMetadata: (
    baseId: string,
    id: string,
    metadata: import("./types").KnowledgeDocumentMetadataUpdate,
  ) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/metadata`,
      {method: "PATCH", body: JSON.stringify(metadata)},
    ),
  searchKnowledge: (
    baseId: string,
    query: string,
    limit = 4,
    includeDiagnostics = false,
    filters?: import("./types").KnowledgeDocumentMetadata,
  ) =>
    request<KnowledgeSearchResponse>(`/knowledge-bases/${baseId}/search`, {
      method: "POST",
      body: JSON.stringify({query, limit, include_diagnostics: includeDiagnostics, filters}),
    }),

  usageOverview: (days = 30) => request<UsageOverview>(`/usage/overview?days=${days}`),
  usageTimeline: (days = 30, bucket = "day") =>
    request<UsageBucket[]>(`/usage/timeline?days=${days}&bucket=${bucket}`),
  usageBreakdown: (days = 30, dimension = "agent") =>
    request<UsageBreakdown[]>(`/usage/breakdown?days=${days}&dimension=${dimension}`),
  usageQuota: () => request<QuotaStatus | null>("/usage/quota"),

  artifact: (id: string) => request<Artifact>(`/artifacts/${encodeURIComponent(id)}`),
  /** 产物预览：Word 文档会被服务端转成 Markdown。 */
  artifactPreview: (id: string) => request<ArtifactPreview>(`/artifacts/${encodeURIComponent(id)}/preview`),
  /**
   * 图片产物的原始字节：接口带 `Content-Disposition: inline`，
   * 界面取回来转 object URL 直接渲染，不用先落盘。
   */
  artifactContent: async (id: string, signal?: AbortSignal) => {
    const res = await fetch(
      `${getApiBase()}/artifacts/${encodeURIComponent(id)}/content`,
      authedInit({signal}, tokenStore.get()),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.blob();
  },
  /** 智能体工作目录（桌面端选中的那个文件夹）的只读浏览：列一层目录。 */
  workspaceListing: (agentId: string, path = "") => {
    const query = path ? `?path=${encodeURIComponent(path)}` : "";
    return request<WorkspaceListing>(`/agents/${encodeURIComponent(agentId)}/workspace${query}`);
  },
  /** 读取工作目录里的一个文件；图片取回来转 object URL，其余格式走下载。 */
  workspaceFile: async (agentId: string, path: string, signal?: AbortSignal) => {
    const query = new URLSearchParams({path});
    const res = await fetch(
      `${getApiBase()}/agents/${encodeURIComponent(agentId)}/workspace/content?${query.toString()}`,
      authedInit({signal}, tokenStore.get()),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.blob();
  },
  /** 本次运行期间工作区里新增/修改的文件（只展示，不能作为输入挂载）。 */
  workspaceChanges: (agentId: string, conversationId: string) => {
    const query = new URLSearchParams({conversation_id: conversationId});
    return request<WorkspaceChanges>(
      `/agents/${encodeURIComponent(agentId)}/workspace/changes?${query.toString()}`,
    );
  },
  artifacts: (
    params: {
      run_id?: string;
      conversation_id?: string;
      /** 该 Agent 名下的全部产物（跨会话）。 */
      agent_id?: string;
      tool_name?: string;
      limit?: number;
      offset?: number;
    } = {},
  ) => {
    const query = new URLSearchParams();
    if (params.run_id) query.set("run_id", params.run_id);
    if (params.conversation_id) query.set("conversation_id", params.conversation_id);
    if (params.agent_id) query.set("agent_id", params.agent_id);
    if (params.offset) query.set("offset", String(params.offset));
    if (params.tool_name) query.set("tool_name", params.tool_name);
    if (params.limit) query.set("limit", String(params.limit));
    const suffix = query.toString();
    return request<Page<Artifact>>(`/artifacts${suffix ? `?${suffix}` : ""}`);
  },

  /** git：平台划定范围内的仓库操作。没划范围时服务端返回 422。 */
  gitRepositories: () => request<{repositories: GitRepository[]; total: number}>("/git/repositories"),
  gitStatus: (repo: string) => request<GitStatus>(`/git/status?repo=${encodeURIComponent(repo)}`),
  gitDiff: (repo: string, path: string, staged = false) =>
    request<GitDiff>(
      `/git/diff?repo=${encodeURIComponent(repo)}&path=${encodeURIComponent(path)}&staged=${staged}`,
    ),
  gitLog: (repo: string, limit = 20) =>
    request<{repo: string; commits: GitCommit[]; total: number}>(
      `/git/log?repo=${encodeURIComponent(repo)}&limit=${limit}`,
    ),
  gitStage: (repo: string, paths: string[]) =>
    request<{repo: string; paths: string[]}>(`/git/stage`, {
      method: "POST",
      body: JSON.stringify({repo, paths}),
    }),
  gitUnstage: (repo: string, paths: string[]) =>
    request<{repo: string; paths: string[]}>(`/git/unstage`, {
      method: "POST",
      body: JSON.stringify({repo, paths}),
    }),
  gitCommit: (repo: string, message: string, includeUnstaged = false) =>
    request<{repo: string; commit: string}>(`/git/commit`, {
      method: "POST",
      body: JSON.stringify({repo, message, include_unstaged: includeUnstaged}),
    }),
  /** git 允许的仓库目录（平台超管）：`.env` 条目 + 界面添加的条目。 */
  gitRoots: () => request<GitRoots>("/git/roots"),
  setGitRoots: (paths: string[]) =>
    request<GitRoots>("/git/roots", {
      method: "PUT",
      body: JSON.stringify({paths}),
    }),

  /** 浏览器会话：只读进程内状态；断开等于关掉那个 Chrome，登录态仍留在 profile 目录。 */
  browserSessions: () => request<BrowserSession[]>("/browser/sessions"),
  closeBrowserSession: (profile: string) =>
    request<{closed: boolean; profile: string}>(`/browser/sessions/${encodeURIComponent(profile)}`, {
      method: "DELETE",
    }),

  /**
   * 实例互联（Bridge）。配对密钥只在建连时提交一次，读接口永远不返回它。
   * 远程 Agent / 审批都从本机 API 转发，浏览器不会直连对端。
   */
  bridgeConnections: () => request<BridgeConnection[]>("/bridge/connections"),
  createBridgeConnection: (data: {name: string; base_url: string; api_key: string}) =>
    request<BridgeConnection>("/bridge/connections", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  deleteBridgeConnection: (connectionId: string) =>
    request<void>(`/bridge/connections/${encodeURIComponent(connectionId)}`, {method: "DELETE"}),
  testBridgeConnection: (connectionId: string) =>
    request<BridgeTestResult>(`/bridge/connections/${encodeURIComponent(connectionId)}/test`, {
      method: "POST",
    }),
  bridgeAgents: () => request<BridgeAgentGroup[]>("/bridge/agents"),
  bridgeApprovals: (status = "pending") =>
    request<BridgeApprovalGroup[]>(`/bridge/approvals?status=${encodeURIComponent(status)}`),
  decideBridgeApproval: (
    connectionId: string,
    approvalId: string,
    action: "approve" | "reject" | "answer",
    payload?: {reason?: string; answers?: {question: string; answer: string}[]},
  ) =>
    request<unknown>(
      `/bridge/connections/${encodeURIComponent(connectionId)}/approvals/${encodeURIComponent(approvalId)}/${action}`,
      {method: "POST", body: JSON.stringify(payload ?? {})},
    ),
};

/**
 * 下载产物文件。
 * 下载接口要带 Authorization 头，所以不能用普通 <a href>——得自己取 blob 再触发保存。
 */
export function downloadArtifact(id: string, filename: string): Promise<void> {
  return downloadFile(`/artifacts/${encodeURIComponent(id)}/download`, filename);
}

/** 下载工作目录里的文件；`download=true` 让服务端强制 attachment。 */
export function downloadWorkspaceFile(agentId: string, path: string, filename: string): Promise<void> {
  const query = new URLSearchParams({path, download: "true"});
  return downloadFile(
    `/agents/${encodeURIComponent(agentId)}/workspace/content?${query.toString()}`,
    filename,
  );
}

export function downloadMessageWord(conversationId: string, messageId: string): Promise<void> {
  return downloadFile(
    `/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/word`,
    "reply.docx",
  );
}

export function downloadUsage(days: number, bucket: string): Promise<void> {
  const params = new URLSearchParams({days: String(days), bucket});
  return downloadFile(`/usage/export?${params}`, `usage-${bucket}-${days}d.xlsx`);
}

export function downloadCrawlFile(jobId: string, path: string, filename: string): Promise<void> {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return downloadFile(`/crawler/jobs/${encodeURIComponent(jobId)}/files/${encoded}`, filename);
}

/** 发布专家包：multipart 上传一个 JSON 包。 */
export async function publishExpertPackage(
  file: File,
): Promise<{name: string; version: string; sha256: string; signed: boolean} | null> {
  const key = tokenStore.get();
  const body = new FormData();
  body.append("file", file);
  const res = await fetch(
    `${getApiBase()}/expert-packages/publish`,
    authedInit(
      {
        method: "POST",
        body,
      },
      key,
    ),
  );
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  return res.json() as Promise<{name: string; version: string; sha256: string; signed: boolean}>;
}
export const backupApi = {
  download: () => downloadFile("/backup/export", `backup-${new Date().toISOString().slice(0, 10)}.json`),
  restore: (file: File) => request<BackupImportResult>("/backup/import", {method: "POST", body: file}),
  /** 自动备份的只读状态：参数只来自服务端环境变量。 */
  schedule: () => request<BackupSchedule>("/backup/schedule"),
  /** 立刻落盘备份到存储后端（本地目录或远端 WebDAV）。 */
  snapshot: () => request<BackupRun>("/backup/snapshot", {method: "POST"}),
  runs: (limit = 20, offset = 0) => request<BackupRunPage>(`/backup/runs?limit=${limit}&offset=${offset}`),
  files: () => request<{items: {key: string}[]; total: number}>("/backup/files"),
};

export const memoryTransferApi = {
  download: (agentId: string) =>
    downloadFile(`/agents/${encodeURIComponent(agentId)}/memories/export`, `agent-${agentId}-memories.json`),
  downloadPackage: (agentId: string) =>
    downloadFile(`/agents/${encodeURIComponent(agentId)}/memories/package`, `agent-${agentId}.hmpkg`),
  uploadPackage: (agentId: string, file: File) =>
    request<{applied: number; skipped: number}>(`/agents/${encodeURIComponent(agentId)}/memories/package`, {
      method: "POST",
      body: file,
    }),
  upload: (agentId: string, file: File) =>
    request<{created: number; skipped: number}>(`/agents/${encodeURIComponent(agentId)}/memories/import`, {
      method: "POST",
      body: file,
    }),
};

async function downloadFile(path: string, filename: string): Promise<void> {
  const key = tokenStore.get();
  const res = await fetch(`${getApiBase()}${path}`, authedInit(undefined, key));
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // 立刻 revoke 会让部分浏览器来不及开始下载，延后一点再回收
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** 流式回调：服务端按 SSE 事件推送。 */
export interface StreamHandlers {
  onStarted?(runId: string, userMessageId?: string): void;
  onModelTurn?(turn: number): void;
  onDelta?(text: string): void;
  onToolCall?(tool: string): void;
  /** result 是工具的原始返回值；renderer 是插件声明的渲染器名（空串＝默认渲染器）。 */
  onToolResult?(tool: string, status: string, result?: unknown, renderer?: string): void;
  onToolLog?(tool: string, stream: string, text: string): void;
  onLimitReached?(reason: string, used: number, limit: number): void;
  onCompleted?(payload: {run_id: string; user_message: Message; assistant_message: Message}): void;
  onEnd?(status: string, reason?: string): void;
  onApprovalRequired?(approvalId: string, tool: string): void;
  onError?(code: string, message: string): void;
}

function handleSseChunk(chunk: string, handlers: StreamHandlers) {
  let event = "message";
  let data = "";
  for (const line of chunk.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return;

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(data) as Record<string, unknown>;
  } catch {
    return;
  }

  if (event === "run.started") {
    const runId = String(payload.run_id ?? "");
    if (typeof payload.user_message_id === "string") handlers.onStarted?.(runId, payload.user_message_id);
    else handlers.onStarted?.(runId);
  } else if (event === "model.turn_started" && typeof payload.turn === "number")
    handlers.onModelTurn?.(payload.turn);
  else if (event === "delta") handlers.onDelta?.(String(payload.text ?? ""));
  else if (event === "tool.call") handlers.onToolCall?.(String(payload.tool ?? ""));
  else if (event === "tool.result") {
    // payload 是解析出来的 JSON，字段类型都不确定，先收窄再往外传。
    const renderer = typeof payload.renderer === "string" ? payload.renderer : undefined;
    handlers.onToolResult?.(
      String(payload.tool ?? ""),
      String(payload.status ?? ""),
      payload.result,
      renderer,
    );
  } else if (event === "run.limit_reached")
    handlers.onLimitReached?.(
      String(payload.reason ?? ""),
      Number(payload.used ?? 0),
      Number(payload.limit ?? 0),
    );
  else if (event === "tool.log")
    handlers.onToolLog?.(
      String(payload.tool ?? ""),
      String(payload.stream ?? ""),
      String(payload.text ?? ""),
    );
  else if (event === "completed") handlers.onCompleted?.(payload as never);
  else if (event === "stream.end")
    handlers.onEnd?.(String(payload.status ?? ""), payload.reason ? String(payload.reason) : undefined);
  else if (event === "run.waiting_approval") {
    notifyPendingApproval(payload);
    handlers.onApprovalRequired?.(String(payload.approval_id ?? ""), String(payload.tool ?? ""));
  } else if (event === "error")
    handlers.onError?.(String(payload.code ?? "error"), String(payload.message ?? ""));
}

async function consumeSse(body: ReadableStream<Uint8Array>, handlers: StreamHandlers): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, {stream: true});
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      handleSseChunk(buffer.slice(0, boundary), handlers);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) handleSseChunk(buffer, handlers);
}

/**
 * 以 SSE 流式发送消息。
 * 注意：这里不能用 EventSource（它只支持 GET 且不能带 Authorization 头），
 * 因此用 fetch + ReadableStream 自己解析。
 */
export function encodeAttachment(file: File): Promise<{filename: string; data_base64: string}> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({filename: file.name, data_base64: String(reader.result).split(",", 2)[1]});
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

export async function sendMessageStream(
  conversationId: string,
  content: string,
  handlers: StreamHandlers,
  files: readonly File[] = [],
  artifactIds?: readonly string[],
): Promise<void> {
  const key = tokenStore.get();
  const attachments = files.length ? await Promise.all(files.map(encodeAttachment)) : undefined;
  const res = await fetch(
    `${getApiBase()}/conversations/${conversationId}/messages/stream`,
    authedInit(
      {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({content, attachments, artifact_ids: artifactIds}),
      },
      key,
    ),
  );
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  if (!res.body) throw new ApiError("当前环境不支持流式响应", 0);
  await consumeSse(res.body, handlers);
}

/**
 * 断线续传：按游标回放某次运行的事件。
 * 服务端会一直跟随到运行结束（或超时），因此这里可能等待较久。
 */
export async function resumeRunStream(runId: string, handlers: StreamHandlers, after = 0): Promise<void> {
  const key = tokenStore.get();
  const res = await fetch(
    `${getApiBase()}/runs/${runId}/events/stream?after=${after}`,
    authedInit(undefined, key),
  );
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  if (!res.body) throw new ApiError("当前环境不支持流式响应", 0);
  await consumeSse(res.body, handlers);
}
