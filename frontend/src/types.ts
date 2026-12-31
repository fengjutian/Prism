import type {SensitivityLevel} from "./types/governance";

export type * from "./types/crawler";
export type * from "./types/governance";
export type * from "./types/integrations";

/** 专家元数据里的快捷提示：聊天页渲染成一颗可点的起始问题。 */
export interface QuickPrompt {
  title: string;
  prompt: string;
  icon?: string;
  color?: string;
}

/**
 * 欢迎语与快捷提示是**呈现层**元数据（由模板带进来，不进版本快照）：
 * 老 Agent 没有这两个字段，所以都可选。
 */
export type LocalDirectoryAccess = "deny" | "read" | "edit";
export interface Agent {
  id: string;
  name: string;
  description: string | null;
  system_prompt: string;
  model: string;
  supports_image_input: boolean;
  skill_names: string[];
  default_knowledge_base_ids?: string[];
  secret_names?: string[];
  welcome_message?: string | null;
  quick_prompts?: QuickPrompt[];
  semantic_cache_enabled?: boolean;
  directory_guard_enabled?: boolean;
  local_directory_access?: LocalDirectoryAccess /** 可处理的数据级别上限（V0.5）；缺省 L4（不限制）。 */;
  sensitivity_cap?: SensitivityLevel;
  avatar_sha256?: string | null;
  avatar_content_type?: string | null;
  avatar_updated_at?: string | null;
  source?: "standard" | "eval";
  is_eval?: boolean;
  created_at: string;
  updated_at: string;

  persona_code?: string | null;
  tool_names?: string[];
  tool_scope?: "all_allowed" | "allowlist" | "none";
  template_state?: {
    slug: string;
    locale: string;
    version: string;
    synced_at: string;
    mode: "manual";
    baseline: Pick<
      Agent,
      "description" | "system_prompt" | "welcome_message" | "quick_prompts" | "skill_names" | "tool_names"
    >;
  } | null;
  owner_id?: string | null;
  labels?: Record<string, unknown>;
}

export interface AgentCapabilityReadiness {
  status: "ready" | "degraded";
  active_skills: string[];
  missing_skills: string[];
  disabled_skills: string[];
  available_tools: string[];
  denied_tools: string[];
  unavailable_tools: string[];
  tool_issues?: Record<string, string>;
  approval_tools?: string[];
  missing_secrets: string[];
  tool_scope: "bound" | "all_enabled";
}

/**
 * Agent 模板：随代码发布的角色定义（内容库，非租户数据）。
 * 列表项不含正文——两百多个模板的正文加起来一百多万字。
 */
export interface AgentTemplate {
  slug: string;
  division: string;
  name: string;
  description: string;
  emoji: string;
  color: string;
  vibe: string;
  /** 专家元数据（可选）：配了专家元数据的模板才带这些。 */
  welcome_message?: string;
  quick_prompts?: QuickPrompt[];
  bundled_skills?: string[];
  bundled_tools?: string[];
  bundled_subagents?: string[];
  /** 默认专家：会出现在「添加默认专家」的一键安装里。 */
  default_expert?: boolean;
}

/** 模板分类（目录）。 */
export interface AgentTemplateDivision {
  id: string;
  label: string;
  icon: string;
  color: string;
}

export interface AgentTemplateList {
  templates: AgentTemplate[];
  divisions: AgentTemplateDivision[];
  locale: string;
  total: number;
}

/** MBTI 人设档案：16 种类型之一。 */
export interface Persona {
  code: string;
  name_zh: string;
  name_en: string;
  nickname_zh: string;
  summary_zh: string;
  summary_en: string;
  descriptors_zh: string;
  descriptors_en: string;
  color: string;
  symbol: string;
  /** 四轴：[极点字母, 百分比] */
  dimensions: {
    ei: (string | number)[];
    sn: (string | number)[];
    tf: (string | number)[];
    jp: (string | number)[];
  };
  behavior: {
    answer_style: string;
    casual_chat: string;
    conflict: string;
    creativity: string;
    emotion: string;
    planning: string;
    answer_style_zh: string;
    casual_chat_zh: string;
    conflict_zh: string;
    creativity_zh: string;
    emotion_zh: string;
    planning_zh: string;
  };
}

export interface PersonaList {
  personas: Persona[];
  total: number;
}

/** 渲染后的人设正文（Markdown）。 */
export interface PersonaPreview {
  code: string;
  preview: string;
}

/** 按人设创建 Agent 的结果。 */
export interface PersonaInstantiateResult {
  agent: Agent;
  system_prompt_max_chars?: number;
}

/** 模板详情：含正文，用于创建前预览。 */
export interface AgentTemplateDetail extends AgentTemplate {
  version?: string;
  content: string;
  locale: string;
}

/** 从模板创建的结果。truncated 表示模板正文超出 system prompt 上限被截断。 */
export interface AgentTemplateInstantiateResult {
  agent: Agent;
  truncated: boolean;
  /** 这次用的上限值：界面把「截断到多少字符」直接说清楚。 */
  system_prompt_max_chars?: number;
  /** 代操作：非空表示当前请求正代表这个平台超管；tenant_id 是目标租户。 */
  impersonator?: string;
  impersonation_mode?: string;
}

/** 一键安装默认专家的结果：created 是新建的，skipped 是同名已存在的。 */
export interface AgentTemplateDefaultsResult {
  created: Agent[];
  skipped: string[];
  truncated?: boolean;
}

/**
 * Agent 的一次配置快照。
 * 列表项不含 snapshot 全文；changed 记的是相对上一版改动的字段名。
 */
export interface AgentVersion {
  id: string;
  agent_id: string;
  version: number;
  label: string | null;
  source: "auto" | "manual" | string;
  changed: string[];
  created_by: string | null;
  created_at: string;
  is_current: boolean;

  snapshot?: Record<string, unknown>;
}

/** 手动存一版时可以看到快照全文。 */
export interface AgentVersionDetail extends AgentVersion {
  snapshot: Record<string, unknown>;
}

/** 回滚结果：报告实际改了哪些字段，否则用户只能自己对比前后两个 Agent。 */
export interface AgentRestoreResult {
  agent: Agent;
  restored_version: number;
  changed_fields: string[];
  /** 快照里引用、但当前已停用的技能：配置恢复了，这几项不会生效。 */
  inactive_skills: string[];
}
export interface Skill {
  id: string;
  name: string;
  description: string;
  enabled: boolean;

  instructions?: string;
  package_source?: string;
  package_dir?: string;
  created_at?: string;
  updated_at?: string;
}

/** SkillHub 里的一个技能包条目（hub 全局共享，installed 是当前租户的状态）。 */

export interface SkillHubEntry {
  id: string;
  name: string;
  description: string;

  resources: string[];

  installed: boolean;
}

/** 已安装的技能包：技能 + 它的资源文件清单。 */

export interface SkillPackage {
  id: string;
  name: string;
  description: string;
  instructions: string;

  enabled: boolean;

  /** 空 = 手工创建/单文件导入；有值 = 来自技能包。 */

  package_source: string;

  /** 资源文件目录（相对 artifact 根）；空 = 没有资源。 */

  package_dir: string;

  resources: string[];

  created_at: string;
  updated_at: string;
}
/** 密钥列表项：明文只在创建响应里出现一次。 */
export interface ApiKeyRow {
  id: string;
  name: string;
  key_prefix: string;
  role: string;
  enabled: boolean;
  created_at: string;
  last_used_at: string | null;
  user_id: string | null;
}
export interface Conversation {
  id: string;
  agent_id: string;
  title: string;
  mode: string;
  /** 会话级模型覆盖；null/缺省表示跟随 Agent */
  model?: string | null;
  /** 会话绑定的知识库；每轮检索后注入上下文 */
  knowledge_base_ids?: string[];
  knowledge_filters?: KnowledgeDocumentMetadata;
  /** 会话累积的数据级别（V0.5）：只升不降，决定外发上限。 */
  sensitivity?: SensitivityLevel;
  created_at: string;
  updated_at: string;

  team_id?: string | null;
}
export interface MessageCitation {
  label: string;
  base_id: string;
  document_id: string;
  document: string;
  chunk_id: string;
  seq: number;
}
// 消息附件的**读**模型。名字必须跟后端的 `MessageAttachmentRead` 对齐：
// 后端还有一个同名前缀的 `MessageAttachment`，那是**上传**用的请求体
// （filename + data_base64），字段完全不同。名字写错会让契约校验拿请求体
// 去比读模型，报出一堆「后端不返回这个字段」的假错。
export interface MessageAttachmentRead {
  id: string;
  filename: string;
  bytes: number;
  chars: number;
  content_type?: string;
  has_original?: boolean;
}
export interface Message {
  verification?: import("./api/schema").components["schemas"]["VerificationSummary"] | null;
  id: string;
  conversation_id: string;
  role: string;
  content: string;
  reasoning?: string;
  created_at: string;
  citations?: MessageCitation[];
  attachments?: MessageAttachmentRead[];
}

/** 列表接口的统一分页信封。 */
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

/**
 * 模型能力（对应后端 `core/model_capabilities.py` 的 `ModelCapabilities`）。
 *
 * 后端是 `extra="forbid"`：字段名写错整份配置在保存时就被拒（422），
 * 所以这里必须与后端字段一一对应，不要自造名字。
 */
export interface ModelCapabilities {
  vision?: boolean;
  embedding?: boolean;
  rerank?: boolean;
  /** 模型输入上下文上限（token）；null = 未知，不做候选过滤。 */
  max_input_tokens?: number | null;
  /** 推理适配器名，见后端 `Adapter` 字面量。 */
  adapter?: string | null;
  /** 推理开关：auto=由后端决定 / enabled=强制开 / disabled=强制关。 */
  mode?: "auto" | "enabled" | "disabled";
  /** 档位值（字符串）。后端按适配器解释成 effort 或整数预算。 */
  effort?: string | null;
}

/**
 * 能力块（对应后端 `local_catalog.py` 的 `CapabilityBlock`）。
 *
 * `default` 对这个供应商的所有模型生效，`models` 按模型 id 覆盖。
 */
export interface CapabilityBlock {
  version?: number;
  default?: ModelCapabilities | null;
  models?: Record<string, ModelCapabilities>;
}

export interface LocalModelProvider {
  id: string;
  name: string;
  base_url: string;
  enabled: boolean;
  models: string[];
  has_key: boolean;
  /** 能力块（原样回读，不含任何凭据）。 */
  capabilities?: CapabilityBlock;
}

export interface ModelFailoverRule {
  id: string;
  primary_model: string;
  fallback_models: string[];
}

export interface ModelFailoverPolicy {
  rules: ModelFailoverRule[];
}

/** 提供商预设（只读建议清单，`GET /api/v1/models/presets`）。 */
export interface ProviderPreset {
  id: string;
  name: string;
  base_url: string;
  /** 上游类型：openai_compatible / ollama / mock / anthropic。 */
  kind: string;
  /** 上游协议：openai_chat_completions / anthropic_messages / ollama_chat。 */
  protocol: string;
  /** 鉴权方式：bearer / x-api-key / none。 */
  auth_style: string;
  models: string[];
  /** 预设的默认能力（扁平的一份）。 */
  capabilities: ModelCapabilities;
  reasoning: {adapter: string | null; modes: string[]; efforts: string[]};
}

export interface SendMessageResponse {
  run_id: string;
  user_message: Message;
  assistant_message: Message;
}

/** 团队成员：一个 Agent + 它擅长什么（角色说明会进协调者的提示词）。 */
export interface TeamMember {
  agent_id: string;
  name: string;
  role: string;
  description: string;
}

/** 多 Agent 协作的团队：一个协调者 + 若干成员。 */
export interface Team {
  id: string;
  name: string;
  description: string;
  supervisor_agent_id: string;
  supervisor_name: string;
  members: TeamMember[];
  max_concurrency: number;
  max_runs_per_batch: number;
  token_budget_per_batch: number | null;
  cost_budget_micros_per_batch: number | null;
  aggregation_strategy: string;
  created_at: string;
  updated_at: string;
}

/** 用户组：一批人作为授权主体。组本身不带权限点，只影响资源共享。 */
export interface UserGroup {
  id: string;
  name: string;
  description: string;
  created_by: string | null;
  member_count: number;
  created_at: string;
  updated_at: string;
}

/** 组成员：`user_id` 指向人（users.id），不是某把密钥。 */
export interface UserGroupMember {
  user_id: string;
  display_name: string;
  subject: string;
}

export interface UserGroupDetail extends UserGroup {
  members: UserGroupMember[];
}

/** 一条按组共享：read 可看，use 可开会话但不能改配置。 */
export interface ResourceGrant {
  id: string;
  group_id: string;
  group_name: string;
  permission: "read" | "use" | string;
  created_at: string;
}

/** 某个 Agent 共享给了谁，以及「我」为什么能看它。 */
export interface AgentAccess {
  agent_id: string;
  owner_id: string | null;
  grants: ResourceGrant[];
  my_permission: string | null;
}

/** 当前登录人的个人资料（自助接口 `/me/profile`），比 `Me` 多出可编辑字段。 */
export interface Profile {
  id: string;
  name: string;
  email: string;
  /** 身份事实，只读展示 */
  role: string;
  auth_method: string;
  auth_source: string;
  platform_admin: boolean;
  tenant_id: string;
  avatar_sha256: string | null;
  avatar_updated_at: string | null;
  created_at: string | null;
}

/** 当前身份：用于决定界面显示哪些操作（真正的校验仍在服务端）。 */
export interface Me {
  key_id: string;
  name: string;
  role: string;
  permissions: string[];
  platform_admin?: boolean;
  /** system prompt 的字符上限：输入框按它设 maxLength。
   * **由服务端下发**，前端不写死——写死就会和运维改配置后的真实上限对不上。 */
  system_prompt_max_chars?: number;
  /** 代操作：非空表示当前请求正代表这个平台超管；tenant_id 是目标租户。 */
  impersonator?: string;
  impersonation_mode?: string;

  auth_method?: string;
}

export interface Tool {
  category?: string | null;
  id: string;
  name: string;
  description: string;
  input_schema: Record<string, unknown>;
  output_schema?: Record<string, unknown> | null;
  permissions: string[];
  timeout_seconds: number;
  execution_type: "builtin" | "executor" | string;
  enabled: boolean;
  /** 平台内建且没有规则命中时默认放行（策略表派生，不落库）。 */
  default_allowed?: boolean;
  config?: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;

  read_only?: boolean;
  requires_approval?: boolean;
  approval_flow_id?: string | null;
}

/** 某个 Agent 视角下的工具可用性。 */
export interface AgentTool {
  bound?: boolean;
  available?: boolean;
  blocking_reasons?: string[];
  error_code?: string | null;
  access_kit?: string | null;
  access_kit_size?: number;
  access_kits?: Record<string, number> | null;
  category?: string;
  read_only?: boolean;
  requires_approval?: boolean;
  missing_dependencies?: string[];
  shell_mode?: "disabled" | "isolated" | "workspace" | "local" | "native" | null;
  shell_runtime?: "node" | "python" | null;
  policy_blocked?: boolean;
  name: string;
  description: string;
  execution_type: string;
  enabled: boolean;
  allowed: boolean;
  reason: string;
}

/** 插件声明的一个「每 Agent 配置」字段。 */
export interface PluginConfigField {
  name: string;
  type: "text" | "number" | "boolean" | "select";
  label: string;
  required: boolean;
  default: unknown;
  options: string[];
  max_length: number;
}

/** 某个 Agent 在一个插件上的配置（值已合并清单默认值）。 */
export interface PluginConfig {
  tool_name: string;
  agent_id: string;
  fields: PluginConfigField[];
  config: Record<string, unknown>;
}

/** 本租户对某个钩子插件的启用记录。 */
export interface PluginHookBinding {
  plugin_name: string;
  events: string[];
  enabled: boolean;
}

/** 钩子视图：已启用的 + 宿主上可用的。 */
export interface PluginHookList {
  bindings: PluginHookBinding[];
  available: string[];
}

/** 插件贡献的一个侧栏应用。入口只能是同源 ui/ 子树下的 ESM。 */
export interface PluginApp {
  id: string;
  name: string;
  labels: Record<string, string>;
  description: string;
  icon: string;
  entry: string;
  entry_url: string;
  permission: string;
  order: number;
  plugin: string;
  version: string;
}

/** 插件目录里已发现的一个插件。 */
export interface Plugin {
  name: string;
  description: string;
  version: string;
  /** tool / skill / hook —— 决定这个插件能贡献什么。 */
  kind: "tool" | "skill" | "hook";
  icon: string;
  group: string;
  input_schema: Record<string, unknown>;
  permissions: string[];
  timeout_seconds: number;
  read_only: boolean;
  requires_approval: boolean;
  /** 每 Agent 配置的字段声明；空数组表示这个插件没有可配置项。 */
  config_fields: PluginConfigField[];
  /** kind=skill 时，插件带来的技能名。 */
  skills: string[];
  /** 本租户是否已经把它注册成工具。 */
  installed: boolean;
  /**
   * 插件声明的界面：
   * - `renderer`：内置渲染器名（空串＝默认渲染器）；
   * - `entry`：插件自带前端入口（相对路径），存在时走宿主内 ESM 加载。
   */
  ui?: {renderer?: string; entry?: string};
  /** 插件贡献的侧栏应用；后端已按权限过滤。 */
  apps?: PluginApp[];
  /** v3 多组件包：工具条目的包 id 与组件 id；v2 为空。 */
  package?: string;
  component?: string;
}

/**
 * 一次工具调用的结果条目。
 * renderer 是插件声明的渲染器名（空串＝默认渲染器），
 * result 是工具的原始返回值——渲染宿主要靠它画表格/键值表。
 */
/**
 * 插件市场里的一个条目。
 * 安装（把代码放进插件目录）只有平台超管能做，所以界面上要能判断。
 */
export interface MarketPlugin {
  id: string;
  name: string;
  title: string;
  description: string;
  summary: string;
  version: string;
  kind: "tool" | "skill" | "hook";
  group: string;
  author: string;
  category: string;
  tags: string[];
  icon: string;
  permissions: string[];
  read_only: boolean;
  renderer: string;
  /** 插件自带前端入口（相对路径，空串表示没有界面）。 */
  ui_entry: string;
  /** kind=tool 时工具的入参 JSON Schema，详情页据此列出参数。 */
  input_schema: Record<string, unknown>;
  requires_approval: boolean;
  /** kind=hook 订阅的事件。 */
  hooks: string[];
  config_fields: PluginConfigField[];
  skills: string[];
  /** 是否已经装进服务端插件目录。 */
  installed: boolean;
  /** 已安装的版本（空串＝没装）。 */
  installed_version: string;
  /** 市场版本是否比已装版本新。 */
  upgrade_available: boolean;
}

export type ToolResultEntry = {
  sourceDocumentId?: string;
  tool: string;
  status: string;
  completedAt: number;
  result: unknown;
  renderer: string;
  errorCode: string;
  errorMessage: string;
};

export interface PolicyRule {
  id: string;
  agent_id: string | null;
  tool_name: string;
  effect: "allow" | "deny" | string;
  priority: number;
  enabled: boolean;
  note: string | null;
  created_at: string;

  approval_flow_id?: string | null;
}

export interface AuditLog {
  id: string;
  run_id: string | null;
  request_id: string | null;
  actor: string;
  action: string;
  resource: string;
  decision: string | null;
  reason: string | null;
  detail: Record<string, unknown> | null;
  created_at: string;
}

/** 从工具结果派生的结构化网络拒绝事件。 */
export interface NetworkEgressEvent {
  id: string;
  audit_log_id: string | null;
  run_id: string | null;
  invocation_id: string | null;
  agent_id: string | null;
  tool_name: string | null;
  job_id: string | null;
  event_time: string | null;
  protocol: string | null;
  method: string | null;
  host: string | null;
  port: number | null;
  reason: string | null;
  created_at: string;
}

/** 审计哈希链校验结论：broken_at 指出首个断裂点的 seq。 */
export interface AuditVerifyResult {
  valid: boolean;
  checked: number;
  legacy: number;
  broken_at: number | null;
  reason: string | null;

  anchored_seq?: number | null;
  anchor_count?: number;
  anchors_valid?: boolean;
  anchors_pending?: number;
  anchor_broken_at?: number | null;
}

export interface Run {
  id: string;
  agent_id: string | null;
  conversation_id: string | null;
  key_id: string | null;
  status: "running" | "succeeded" | "failed" | string;
  model: string | null;
  iterations: number;
  tool_calls: number;
  prompt_chars: number;
  answer_chars: number;
  error_code: string | null;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;

  release_id?: string | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
}

export interface RunEvent {
  id: string;
  run_id: string;
  seq: number;
  type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

/** 目标计划：跨会话交接的锚点。`plan_id` 是计划的稳定身份。 */
export interface GoalPlan {
  plan_id: string;
  goal: string;
  status: string;
  /** 当前归属的会话：交接后指向新会话。 */
  conversation_id: string | null;
  /** 最初产生这份计划的会话，交接后也不变。 */
  origin_conversation_id: string | null;
  run_id: string | null;
  agent_id: string | null;
  stage_total: number;
  stage_passed: number;
  handoff_from: string | null;
  handoffs: number;
  created_at: string;
  updated_at: string;
}

export interface GoalPlanDetail extends GoalPlan {
  /** 计划本体（阶段 / 任务树 / 执行步骤 / 上限）。 */
  plan: Record<string, unknown>;
  /** 交接包：目标、已确认成果、未完成步骤、限制。 */
  handoff: Record<string, unknown>;
}

export interface GoalPlanHandoff {
  plan_id: string;
  goal: string;
  status: string;
  /** 已确认的成果（带证据）：新会话不要重复这些写入。 */
  confirmed: Array<Record<string, unknown>>;
  /** 还没做完的阶段。 */
  remaining: Array<Record<string, unknown>>;
  /** 任务树里还没做完的节点。 */
  remaining_tasks: Array<Record<string, unknown>>;
  limits: Record<string, number>;
  next_stage: Record<string, unknown> | null;
  origin_conversation_id: string | null;
  conversation_id: string | null;
  handoffs: number;
  from_conversation_id: string | null;
  to_conversation_id: string | null;
}

export interface ToolInvocation {
  id: string;
  run_id: string;
  agent_id: string | null;
  conversation_id: string | null;
  tool_name: string;
  arguments: Record<string, unknown>;
  result: unknown;
  status: string;
  error_code: string | null;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface Tenant {
  id: string;
  name: string;
  status: "active" | "disabled" | string;
  created_at: string;
}

export interface Membership {
  id: string;
  subject: string;
  role: "admin" | "developer" | "viewer" | string;
  /** 可读的数据级别上限（V0.5）；缺省 L4（不限制）。 */
  max_sensitivity?: SensitivityLevel;
  created_at: string;
}

export interface Memory {
  id: string;
  agent_id: string | null;
  content: string;
  tags: string[];
  source_conversation_id: string | null;
  /** 记忆级别（V0.5）：从会话提炼时继承会话级别。 */
  sensitivity?: SensitivityLevel;
  created_at: string;

  updated_at?: string;
}

export interface MemoryReviewItem {
  kind: "candidate" | "recall";
  id: string;
  content: string;
  quote: string;
  status: string;
  confidence: string;
  importance: string;
  subject: string;
  actions: string[];
}

export interface MemoryPolicy {
  profile: string;
  instructions: string;
  suppressed_ids: string[];
  reviewed_ids: string[];
}

export interface MemoryToken {
  id: string;
  label: string;
  prefix: string;
  read_only: boolean;
  created_at: string;
  revoked_at: string | null;
}

export interface MemoryEvidence {
  id: string;
  content: string;
  event_type: string;
  timestamp: string;
}

export interface MemoryEpisode {
  id: string;
  summary: string;
  quote: string;
  emotion: string;
  intensity: number;
  topics: string[];
  occurred_at: string;
}

export interface MemoryJournalEntry {
  id: string;
  action: string;
  actor: string;
  note: string;
  atom_id: string | null;
  candidate_id: string | null;
  timestamp: string;
}

export interface MemoryDetail {
  id: string;
  content: string;
  quote: string;
  confidence: string;
  importance: string;
  occurred_at: string;
  created_at: string;
  agent_id: string | null;
  tags: string[];
  sensitivity?: string;
  source_conversation_id: string | null;
  evidence: MemoryEvidence[];
}

export interface MemoryCandidate {
  id: string;
  title: string;
  assertion: string;
  quote: string;
  status: string;
  confidence: string;
  importance: string;
  subject: string;
  created_at: string;
}

export interface Approval {
  id: string;
  run_id: string;
  tool_name: string;
  call_id: string | null;
  arguments: Record<string, unknown>;
  status: string;
  decided_by: string | null;
  reason: string | null;
  created_at: string;
  decided_at: string | null;
  /** 多级审批：流程快照、当前步骤与超时时间 */
  flow_id?: string | null;
  steps?: {seq: number; title: string; required_roles: string[]; required_user_ids: string[]}[];
  current_step?: number;
  total_steps?: number;
  current_step_title?: string | null;
  expires_at?: string | null;
  decisions?: {step: number; actor: string; decision: string; comment: string | null; created_at: string}[];
}

export interface ApprovalFlowStep {
  title: string;
  required_roles: string[];
  required_user_ids: string[];

  seq?: number;
}

export interface ApprovalFlow {
  id: string;
  name: string;
  description: string | null;
  enabled: boolean;
  steps: ApprovalFlowStep[];
  created_at: string;
  updated_at: string;
}

export interface CronJob {
  id: string;
  agent_id: string;
  conversation_id: string | null;
  name: string;
  prompt: string;
  schedule: string;
  enabled: boolean;
  next_run_at: string;
  last_run_at: string | null;
  last_status: string | null;
  last_error: string | null;
  created_at: string;

  updated_at?: string;
}

/** 知识库：文档集合，检索单位是块（chunk）而不是整篇文档。 */
export interface KnowledgeBase {
  id: string;
  name: string;
  description: string;
  allowed_agent_ids?: string[];
  embedding_model: string;
  chunk_count: number;
  created_at: string;
  /** 库级数据级别（V0.5）：其下未显式打标的文档继承它。 */
  sensitivity?: SensitivityLevel;
  document_counts?: {
    total: number;
    ready: number;
    pending: number;
    failed: number;
    updating?: number;
    update_failed?: number;
  };

  owner_id?: string | null;
  labels?: Record<string, unknown>;
}

/** 文档元信息；原文不随列表返回，避免一次拉回全部正文。 */
export interface KnowledgeDocument {
  id: string;
  knowledge_base_id: string;
  name: string;
  folder_path?: string;
  editable_text?: boolean;
  category?: string;
  source?: string;
  /** 文档级数据级别（V0.5）与它的来源：manual / inherited / policy。 */
  sensitivity?: SensitivityLevel;
  sensitivity_source?: string;
  chunk_count: number;
  created_at: string;
  /** 索引状态：pending（排队中）/ ready（可检索）/ failed（失败）。 */
  index_status?: string;
  /** 索引失败的原因；成功时为空串。 */
  index_error?: string;
  update_status?: string;
  update_error?: string;
}

export interface KnowledgeDocumentText {
  content: string;
  revision: string;
  draft_content?: string | null;
}

export interface KnowledgeFolder {
  name: string;
  path: string;
}

export interface KnowledgeFolderSyncEntry {
  id: string;
  sync_relative_path: string;
  sync_digest: string;
  index_status: string;
  update_status: string;
}

export interface KnowledgeDocumentMetadata {
  category?: string;
  source?: string;
}

/** 文档元数据更新：比筛选条件多一个级别（V0.5）。 */
export interface KnowledgeDocumentMetadataUpdate extends KnowledgeDocumentMetadata {
  sensitivity?: SensitivityLevel;
}

/** 索引任务：文件上传后排队的解析/OCR/切块任务。 */
export interface IndexJob {
  id: string;
  knowledge_base_id: string;
  document_id: string;
  filename: string;
  status: string;
  error: string;
  chunk_count: number;
  attempts: number;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  input_source?: "original_file" | "existing_text" | "submitted_text" | null;
}

/** OCR 引擎状态：扫描件能不能救，看这个。 */
export interface OcrStatus {
  provider: string;
  available: boolean;
  detail: string;
}

export interface KnowledgeSearchHit {
  document: string;
  document_id: string;
  seq: number;
  score: number;
  text: string;
  matched_text?: string;
  parent_seq?: number | null;
  parent_reason?: string;

  citation?: string;
}

export interface KnowledgePassage {
  seq: number;
  text: string;
  page_number?: number | null;
  parent_seq?: number | null;
}

export interface KnowledgeChunk extends KnowledgePassage {
  id: string;
}

export interface KnowledgeSearchDiagnostics {
  mode: "lexical" | "vector" | "hybrid";
  scanned_chunks: number;
  scan_truncated: boolean;
  candidates: number;
  indexed_candidates?: number;
  vector_indexed_candidates?: number;
  scan_ms: number;
  embedding_ms: number;
  ranking_ms: number;
  rerank_ms?: number;
  rerank_status?: "disabled" | "skipped" | "applied" | "fallback";
  keyword_candidates?: number | null;
  semantic_candidates?: number | null;
  hits?: {keyword_rank?: number | null; semantic_rank?: number | null}[] | null;
}

export interface KnowledgeSearchResponse {
  hits: KnowledgeSearchHit[];
  count: number;
  diagnostics?: KnowledgeSearchDiagnostics | null;
}

export interface KnowledgeGraphStats {
  built: boolean;
  documents_total: number;
  documents_ready: number;
  documents_partial?: number;
  documents_pending: number;
  documents_failed: number;
  entities: number;
  relations: number;
}

export interface KnowledgeGraphJob {
  id: string;
  knowledge_base_id: string;
  kind?: string;
  status: "pending" | "running" | "succeeded" | "failed" | string;
  total_documents: number;
  processed_documents: number;
  total_chunks: number;
  processed_chunks: number;
  entity_count: number;
  relation_count: number;
  error: string;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface KnowledgeGraphStatus {
  job: KnowledgeGraphJob | null;
  community_job?: KnowledgeGraphJob | null;
  stats: KnowledgeGraphStats;
}

export interface KnowledgeGraphEntity {
  id: string;
  name: string;
  type: string;
  description: string;
  mentions: number;
}

export interface KnowledgeGraphRelation {
  source: string;
  target: string;
  label: string;
  description: string;
  strength: number;
  document_id?: string;
  chunk_id?: string;
  hop?: number;
}

export interface KnowledgeGraphChunk {
  chunk_id: string;
  document_id: string;
  document: string;
  seq: number;
  text: string;
}

export interface KnowledgeGraphSearchResponse {
  entities: KnowledgeGraphEntity[];
  relations: KnowledgeGraphRelation[];
  chunks: KnowledgeGraphChunk[];
  facts: string[];
  communities?: KnowledgeGraphCommunity[];
}

export interface KnowledgeGraphSearchOptions {
  max_hops?: number;
  labels?: string[];
  category?: string;
  source?: string;
  document_id?: string;
  created_after?: string;
  created_before?: string;
}

export interface KnowledgeGraphEntityDetail {
  entity: KnowledgeGraphEntity;
  relations: KnowledgeGraphRelation[];
  chunks: KnowledgeGraphChunk[];
}

export interface KnowledgeGraphCommunity {
  id: string;
  kind: "community" | "global" | string;
  community_key?: string;
  title: string;
  summary: string;
  entity_count: number;
  relation_count: number;
  sensitivity?: string;
  level?: number;
  parent_key?: string;
  entity_keys?: string[];
  document_ids?: string[];
  chunk_ids?: string[];
  score?: number;
  chunks?: KnowledgeGraphChunk[];
  created_at: string;
}

export interface KnowledgeGraphAlias {
  id: string;
  alias_name: string;
  canonical_name: string;
  alias_key: string;
  canonical_key: string;
  created_at: string;
}

export interface KnowledgeGraphAliasSuggestion {
  name: string;
  name_key: string;
  type: string;
  mentions: number;
  score: number;
  reason: "lexical" | "vector" | "both" | string;
}

export interface KnowledgeGraphAliasPreview {
  alias_name: string;
  canonical_name: string;
  alias_key: string;
  canonical_key: string;
  alias_mentions: number;
  canonical_mentions: number;
  alias_relations: number;
  self_loops: number;
  document_count: number;
  existing_alias: boolean;
  existing_canonical_key: string;
  would_create_cycle: boolean;
}

export interface KnowledgeGraphNode {
  id: string;
  name: string;
  type: string;
  mentions: number;
  degree: number;
  community_key?: string;
  community_title?: string;
}

export interface KnowledgeGraphEdge {
  source: string;
  target: string;
  labels: string[];
  weight: number;
}

export interface KnowledgeGraphView {
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
}

/** 用量报表：窗口内的总量指标。 */
export interface UsageOverview {
  days: number;
  runs: number;
  succeeded: number;
  failed: number;
  running: number;
  tool_calls: number;
  prompt_chars: number;
  answer_chars: number;
  errors: number;
  avg_duration_ms: number;
  agents: number;
  models: number;
  tools: number;
  daily_run_quota: number;
  // token 口径：只有模型上报过 usage 的运行才计入
  prompt_tokens: number;
  completion_tokens: number;
  runs_with_usage: number;
  usage_coverage: number;
  // 金额口径（微单位，1e-6 币种单位）：token 已上报且价格表命中的运行才计入
  cost_micros: number;
  runs_with_cost: number;
  cost_coverage: number;
  currency: string;
}

/** 用量报表：时间桶上的一格。 */
export interface UsageBucket {
  key: string;
  runs: number;
  succeeded: number;
  failed: number;
  running: number;
  tool_calls: number;
  prompt_chars: number;
  answer_chars: number;
  errors: number;
  avg_duration_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  runs_with_usage: number;
  usage_coverage: number;
  cost_micros: number;
  runs_with_cost: number;
  cost_coverage: number;
  currency: string;
}

/** 用量报表：维度分解上的一项（label 是给人看的名字）。 */
export interface UsageBreakdown extends UsageBucket {
  label: string;
}

/**
 * Agent 的一次发布。
 * channel=stable 为全量；canary 按 traffic_percent 抽流量（上限 99）。
 * snapshot 是发布时固化的配置副本，之后改 Agent 不影响它。
 */
export interface AgentRelease {
  id: string;
  agent_id: string;
  version_id: string;
  version: number;
  channel: "stable" | "canary" | string;
  traffic_percent: number;
  status: "active" | "archived" | string;
  label: string | null;
  published_by: string | null;
  snapshot: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** Secret 的元数据。**没有明文**——写进去就只在工具调用时解出来。 */
export interface Secret {
  id: string;
  name: string;
  key_version: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

/** 渠道类型的表单字段元数据；密码字段只声明，不回传值。 */
export interface ChannelField {
  name: string;
  label: string;
  kind: string;
  required: boolean;
  placeholder: string;
  help: string;
}
export interface ChannelKind {
  kind: string;
  label: string;
  description: string;
  fields: ChannelField[];
}
/** 一个渠道实例：钉钉 / 企业微信 / 微信公众号。 */
export interface Channel {
  id: string;
  agent_id: string;
  kind: string;
  name: string;
  enabled: boolean;
  /** 非敏感配置；密码字段永远不在里面。 */
  config: Record<string, unknown>;
  /** 已设置的密码字段名，用于显示「已配置」。 */
  secrets_set: string[];
  /** 平台回调地址（不含域名）。 */
  webhook_path: string;
  created_at: string;
  updated_at: string;
}
/** 渠道连接检查结果：凭据错误是 ok=false，不是 HTTP 5xx。 */
export interface ChannelProbeResult {
  ok: boolean;
  detail: string;
  latency_ms: number;
}

export interface BotCreatorProvider {
  platform: string;
  label: string;
  qr_available: boolean;
  manual_required: boolean;
  setup_url: string;
  steps: string[];
}

export interface BotCreatorSession {
  id: string;
  platform: string;
  status: string;
  qr_url: string;
  expire_in: number;
  error: string;
  app_id: string;
  has_app_secret: boolean;
  channel_id: string;
  events: string[];
  setup_url: string;
  steps: string[];
}

/**
 * 隔离执行器的文件产物索引。
 * 列表不返回文件内容，下载走 /artifacts/{id}/download。
 */
/** 产物的在线预览：当前是 Word 文档转出来的 Markdown。 */
export interface ArtifactPreview {
  artifact_id: string;
  filename: string;
  format: string;
  markdown: string;
}

/**
 * 智能体工作目录里的一项。
 * `path` 是相对授权目录的路径（`/` 分隔），目录为 `dir`。
 */
export interface WorkspaceEntry {
  name: string;
  path: string;
  type: "dir" | "file";
  size?: number | null;
  modified_at?: string | null;
}

/** 一次运行期间在工作区里新增/修改的文件（只展示，不是产物索引）。 */
export interface WorkspaceChange {
  path: string;
  size: number;
  modified_at: string;
}

/** 本次运行的「本地文件」清单。 */
export interface WorkspaceChanges {
  run_id?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  entries: WorkspaceChange[];
  truncated: boolean;
}

/** 工作目录一层的内容（不递归）。 */
export interface WorkspaceListing {
  root: string;
  /** 当前目录的相对路径；`.` 表示根目录 */
  path: string;
  entries: WorkspaceEntry[];
  truncated: boolean;
}

export interface Artifact {
  id: string;
  invocation_id: string;
  run_id: string;
  tool_name: string;
  path: string;
  size_bytes: number;
  sha256: string;
  /** 产物级别（V0.5）：继承本次运行的级别。 */
  sensitivity?: SensitivityLevel;
  created_at: string;
}

/** 工作流定义（V1.0）：spec 是归一化后的节点图 DSL。 */
export interface WorkflowDefinition {
  id: string;
  name: string;
  description: string | null;
  spec: Record<string, unknown>;
  version: number;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkflowApproval {
  node_id?: string;
  ask?: string;
  token?: string;
  requested_at?: string;
}

export interface WorkflowInteraction {
  node_id: string;
  kind: "approval" | "form" | "delay" | "subflow" | string;
  token?: string;
  ask?: string;
  fields?: WorkflowFormField[];
  resume_at?: string;
  workflow?: string;
  child_execution_id?: string | null;
}

/**
 * 一次节点图执行。node_outputs 是「节点 id → 该节点的产出」；
 * 被跳过的分支不在 node_outputs 里，但会计入 step。
 */
export interface WorkflowFormField {
  name: string;
  label?: string;
  type?: string;
  required?: boolean;
  options?: string[];
}
export interface WorkflowExecutionDetail {
  id: string;
  kind: string;
  status: string;
  step: number;
  workflow_id: string | null;
  current_node: string | null;
  output: Record<string, unknown> | null;
  error_code: string | null;
  error_message: string | null;
  attempts: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  node_outputs: Record<string, unknown> | null;
  approval: WorkflowApproval | null;
  form: {node_id: string; ask: string; fields: WorkflowFormField[]; token?: string} | null;
  delay: {node_id: string; resume_at: string} | null;
  subflow: {node_id: string; workflow: string; child_execution_id: string | null} | null;
  input: Record<string, unknown> | null;
  node_state: Record<string, Record<string, unknown>> | null;
  node_policies: Record<string, {kind?: string; join?: string; on_error?: string}> | null;
  interactions: WorkflowInteraction[] | null;
}

export interface WorkflowSpecValidation {
  valid: boolean;
  node_count: number;
  edge_count: number;
  mermaid: string | null;
}

/**
 * 当前窗口的配额状态（AI 网关）。
 * used = 已结算 + 已预留未结算；resets_at 是窗口重置时间。
 */
export interface QuotaStatus {
  scope_type: string;
  scope_id: string;
  window_kind: string;
  limit_tokens: number;
  limit_runs: number | null;
  consumed_tokens: number;
  reserved_tokens: number;
  used_tokens: number;
  consumed_runs: number;
  source: string;
  window_start: string;
  resets_at: string;
}

/** 个人偏好：按身份存、服务端持久化。键由后端校验（限长 120），值限 64 KiB。 */
export interface PreferenceRead {
  preferences: Record<string, unknown>;
}

/** 管理员后台：平台级租户视图（跨租户）。 */
export interface AdminTenantRow {
  id: string;
  name: string;
  status: string;
  created_at: string;
  updated_at: string;
  member_count: number;
  api_key_count: number;
}

/** 管理员后台：跨租户的成员关系。 */
export interface AdminMemberRow {
  id: string;
  tenant_id: string;
  subject: string;
  role: string;
  created_at: string;
}

/** 管理员后台：跨租户的密钥（只有摘要与前缀，没有明文）。 */
export interface AdminApiKeyRow {
  id: string;
  name: string;
  tenant_id: string;
  role: string;
  enabled: boolean;
  is_platform_admin: boolean;
  key_prefix: string;
  created_at: string;
  last_used_at: string | null;
  /** 这把密钥绑到了谁（null = 还没绑）。 */
  user_id: string | null;
  user_subject: string | null;
  user_display_name: string | null;
}

/** 「人」：偏好这类个人数据归属到人，而不是归属到某把密钥。 */
export interface UserRow {
  id: string;
  tenant_id: string;
  subject: string;
  display_name: string;
  /** oidc / api_key / local */
  auth_source: string;
  created_at: string;
  updated_at: string;
}

/** 管理员后台：某个租户里的人，以及每人名下的密钥。 */
export interface AdminUserRow extends UserRow {
  api_keys: AdminApiKeyRow[];
}

/** 管理员后台：平台级概览计数。 */
export interface AdminOverview {
  tenants: number;
  active_tenants: number;
  api_keys: number;
  memberships: number;
  tool_definitions: number;
  runs: number;
  artifacts: number;
  audit_logs: number;
}

/** MCP 服务器：环境变量声明的，或从市场装进来的。 */
export interface McpServer {
  name: string;
  description: string;
  command: string;
  args: string[];
  /** 只列环境变量名，不列值。 */
  env_keys: string[];
  timeout_seconds: number;
  source: "env" | "installed" | string;
  /** streamable-http 的地址；非平台超管拿到空串（地址里可能带 token）。 */
  url: string;
  /** stdio（本地子进程）/ http（streamable-http）。 */
  transport: "stdio" | "http" | string;
  /** 只列请求头名，不列值。 */
  header_keys: string[];
}

/** MCP 服务器清单的响应信封。 */
export interface McpServerList {
  servers: McpServer[];
}

/** MCP 市场里的一个条目。 */
export interface McpMarketEntry {
  name: string;
  description: string;
  command: string;
  args: string[];
  env_keys: string[];
  timeout_seconds: number;
  installed: boolean;
  url: string;
  transport: "stdio" | "http" | string;
  header_keys: string[];
}

/** MCP 市场清单的响应信封。 */
export interface McpMarketList {
  entries: McpMarketEntry[];
}

/** git 仓库：平台划定范围内的仓库根。 */
export interface GitRepository {
  id: string;
  name: string;
  path: string;
  is_repo: boolean;
}

/** 一条允许的仓库目录：`source=env` 由运维写在 .env，`ui` 是界面上加的。 */
export interface GitRootEntry extends GitRepository {
  source: string;
}

/** 允许的仓库目录清单（只有平台超管能看）。 */
export interface GitRoots {
  roots?: GitRootEntry[];
  total: number;
  enabled: boolean;
}

/** git 状态里的一个文件改动。 */
export interface GitFileChange {
  path: string;
  status: string;
  staged: boolean;
  added: number | null;
  removed: number | null;
  orig_path: string | null;
}

/** git 仓库状态快照。 */
export interface GitStatus {
  repo: string;
  is_repo: boolean;
  git_available: boolean;
  branch: string | null;
  upstream: string | null;
  ahead: number;
  behind: number;
  head: string | null;
  files: GitFileChange[];
  file_count: number;
  added: number;
  removed: number;
}

/** 单个文件的 git 差异。 */
export interface GitDiff {
  repo: string;
  path: string;
  diff: string;
  truncated: boolean;
}

/** 一条 git 提交记录。 */
export interface GitCommit {
  hash: string;
  short: string;
  author: string;
  date: string;
  subject: string;
}

/** 最近一次截图对应的产物（浏览器会话面板用）。 */
export interface BrowserScreenshot {
  artifact_id: string | null;
  path: string | null;
  size: number | null;
}

/** 一个活着的浏览器会话：后端进程内状态，不是历史记录。 */
export interface BrowserSession {
  profile: string;
  agent_id: string | null;
  started_at: number;
  uptime_seconds: number;
  idle_seconds: number;
  last_action: string | null;
  last_url: string | null;
  last_screenshot: BrowserScreenshot | null;
}

/** 内容审核策略：input 在调用模型前检查，output 在回复落库前检查。 */
export interface GuardrailRule {
  name: string;
  pattern: string;
  flags?: string;
}
export interface GuardrailPolicyConfig {
  prompt?: string;
  categories?: {name: string; description?: string}[];
  max_chars?: number;
  on_missing_evidence?: "skip" | "block";
}
export interface GuardrailPolicy {
  id: string;
  name: string;
  direction: "input" | "output" | string;
  action: "block" | "redact" | "log" | string;
  kind?: "regex" | "model" | "grounding" | string;
  rules: (GuardrailRule | Record<string, unknown>)[];
  config?: GuardrailPolicyConfig;
  model?: string;
  timeout_seconds?: number | null;
  failure_policy?: "" | "fail_open" | "fail_closed" | string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}
/** 一份策略文档（导出/导入、平台模板共用）。 */
export interface GuardrailPolicyInput {
  name: string;
  direction: string;
  action: string;
  kind?: string;
  rules?: unknown[];
  config?: GuardrailPolicyConfig;
  model?: string;
  timeout_seconds?: number | null;
  failure_policy?: string;
  enabled?: boolean;
}
export interface GuardrailPolicyDocument {
  format_version: number;
  policies: GuardrailPolicyInput[];
}
export interface GuardrailPolicyImport extends GuardrailPolicyDocument {
  replace?: boolean;
}
export interface GuardrailPolicySnapshotRead {
  id: string;
  version: number;
  note: string;
  policy_count: number;
  created_by: string;
  created_at: string;
}
export interface GuardrailTemplate {
  id: string;
  name: string;
  description: string;
  version: number;
  enabled: boolean;
  effective_enabled: boolean;
  is_builtin: boolean;
  policy_count: number;
  policies: GuardrailPolicyInput[];
  overridden: boolean;
  override_enabled: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
}
export interface GuardrailTemplateVersion {
  id: string;
  template_id: string;
  version: number;
  name: string;
  description: string;
  policies: GuardrailPolicyInput[];
  created_by: string;
  created_at: string;
}
export interface GuardrailTemplateInput {
  name: string;
  description?: string;
  policies: GuardrailPolicyInput[];
  enabled?: boolean;
}
export interface GuardrailTemplateOverrideInput {
  enabled: boolean;
  policies?: GuardrailPolicyInput[] | null;
}
export interface GuardrailImportResult {
  created: number;
  updated: number;
  snapshot_version: number;
}
export interface GuardrailRestoreResult {
  restored: number;
  created: number;
  updated: number;
  snapshot_version: number;
}
export interface GuardrailTemplateApplyResult {
  created: number;
  skipped: string[];
  template: string;
}

/** 命中事件：只有哈希与长度，没有原文。 */
export interface GuardrailEvent {
  id: string;
  policy_id: string | null;
  direction: string;
  action: string;
  rule: string;
  content_sha256: string;
  content_chars: number;
  run_id: string | null;
  created_at: string;
}

export interface SemanticCacheStats {
  entries: number;
  hits: number;
}

/**
 * 运行时配置白名单里的一个键。
 *
 * 列表接口**不返回值**：只有 `has_value`（本租户有没有覆盖）与 `source`
 * （生效值来自哪一层），避免把加密落库的明文经接口原样吐出来。
 */
export interface RuntimeSettingItem {
  key: string;
  label: string;
  description: string;
  value_type: "int" | "float" | "bool" | "str" | string;
  minimum: number | null;
  maximum: number | null;
  has_value: boolean;
  /** env＝运维显式设的环境变量（优先级最高）/ tenant＝界面覆盖 / default＝默认值。 */
  source: "env" | "tenant" | "default" | string;
  updated_by: string | null;
  updated_at: string | null;
  created_at: string | null;
}

export interface RuntimeSettingsRead {
  enabled: boolean;
  items: RuntimeSettingItem[];
}

/**
 * 部署级能力的当前状态。
 *
 * `degraded` 与 `disabled` 必须分开：前者缺依赖/配置、需要动作，
 * 后者是产品决定（例如浏览器默认关闭）——混在一起看板会永远「红着」。
 */
export interface CapabilityStatus {
  id: string;
  area: string;
  label: string;
  status: "available" | "degraded" | "disabled" | "unknown";
  reason: string;
  fix: string;
  location: string;
}

export interface DegradationReport {
  generated_at: string;
  summary: Record<string, number>;
  capabilities: CapabilityStatus[];
}

/** 一个键当前实际生效的值。 */
export interface RuntimeSettingEffective {
  key: string;
  value: unknown;
  source: string;
}

export interface RuntimeSettingsEffective {
  items: RuntimeSettingEffective[];
}

/** 一次落盘备份的执行记录。 */
export interface BackupRun {
  id: string;
  tenant_id: string;
  trigger: "manual" | "scheduled" | string;
  status: "pending" | "running" | "succeeded" | "failed" | string;
  storage_key: string | null;
  size_bytes: number | null;
  error: string | null;
  attempts: number;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface BackupRunPage {
  items: BackupRun[];
  total: number;
  limit: number;
  offset: number;
}

/** 自动备份的只读状态：参数只来自环境变量，界面不提供写入。 */
export interface BackupSchedule {
  enabled: boolean;
  cron: string;
  cron_valid: boolean;
  next_run_at: string | null;
  retention: number;
  tick_seconds: number;
  storage_backend: string;
  remote: boolean;
}

/**
 * 一次模型请求的上下文占用分解（运行事件里的 `payload.context`）。
 *
 * 字符口径是**预算口径**：与裁剪历史用的预算是同一个口径，
 * `used_chars` 能直接和 `budget_chars` 比。
 *
 * token 口径是**估算**（3.2 字符/token，与配额预留同一个系数）：
 * 服务端没开启估算时整组 `*_tokens` 字段都不在——所以都是可选的，
 * 缺了显示「—」，不能当成 0。
 */
export interface ContextBreakdown {
  budget_chars: number;
  used_chars: number;
  system_chars: number;
  agent_prompt_chars: number;
  skills_chars: number;
  mode_hint_chars: number;
  memory_chars: number;
  summary_chars: number;
  history_chars: number;
  tool_result_chars: number;
  overhead_chars: number;
  tool_spec_chars: number;
  kept_messages: number;
  dropped_messages: number;
  truncated_newest: boolean;
  /** system 的内部构成能不能还原（续跑时拿不到拼装过程，为 false）。 */
  system_parts_known: boolean;
  /** 消息部分超出了声明的预算。 */
  over_budget: boolean;
  /** 一次请求真正带走的字符数（消息 + 工具定义）。 */
  request_chars: number;

  /** 预算的 token 对照（同一个预算换个单位）。 */
  budget_tokens?: number;
  /** 消息部分占用的 token 估算值。 */
  used_tokens?: number;
  system_tokens?: number;
  agent_prompt_tokens?: number;
  skills_tokens?: number;
  mode_hint_tokens?: number;
  memory_tokens?: number;
  summary_tokens?: number;
  history_tokens?: number;
  tool_result_tokens?: number;
  overhead_tokens?: number;
  tool_spec_tokens?: number;
  /** 一次请求真正带走的 token 估算值（消息 + 工具定义）。 */
  request_tokens?: number;
  /** 这组 token 是估算值，不是模型上报的精确用量。 */
  token_estimated?: boolean;
  /** 估算来源（当前是 "chars-3.2"）。 */
  token_source?: string;
}

/** 一条斜杠命令的目录项（服务端是唯一真相源）。 */
export interface SlashCommandSpec {
  name: string;
  command: string;
  aliases: string[];
  usage: string;
  description: string;
  category: string;
  /** client＝浏览器就地执行；server＝回服务端执行。 */
  action: "client" | "server" | string;
  handler: string;
}

/** 服务端命令的执行结果：正文 + 供卡片渲染的结构化数据。 */
export interface SlashExecuteResult {
  command: string;
  title: string;
  content: string;
  data: Record<string, unknown> | null;
}
/** 会话历史的一版快照（列表项不带正文）。 */
export interface ConversationVersion {
  id: string;
  conversation_id: string;
  version: number;
  message_count: number;
  source: "auto" | "manual" | "fork" | string;
  label: string | null;
  run_id: string | null;
  created_by: string | null;
  created_at: string;
}

/** 快照正文：恢复时按这份消息列表复制。 */
export interface ConversationVersionMessage {
  role: string;
  content: string;
  created_at: string | null;
}

export interface ConversationVersionDetail extends ConversationVersion {
  snapshot: ConversationVersionMessage[];
  summary: string | null;
  summary_message_count: number;
}

export interface ConversationRestoreResult {
  conversation: Conversation;
  message_count: number;
  version: number;
  restored_from: string;
}
/** 成员邀请（列表项；明文令牌只在创建响应里出现一次）。 */
export interface Invitation {
  id: string;
  email: string;
  provider: string;
  role: string;
  invited_by: string | null;
  expires_at: string;
  accepted_at: string | null;
  created_at: string;
  status: "pending" | "accepted" | "expired" | string;
}

export interface InvitationCreated extends Invitation {
  token: string;
}
/** 平台超管的代操作授权。 */
export interface ImpersonationGrant {
  id: string;
  tenant_id: string;
  grantor: string;
  target_user: string | null;
  reason: string;
  mode: "read_only" | "read_write" | string;
  expires_at: string;
  revoked_at: string | null;
  created_at: string;
}

export interface ImpersonationGrantCreated extends ImpersonationGrant {
  token: string;
}
/** 专家市场里的一个包（列表项）。 */
export interface ExpertPackage {
  id: string;
  name: string;
  description: string;
  author: string | null;
  latest_version: string | null;
  signed: boolean;
  installed_version: string | null;
  updated_at: string;
}

export interface ExpertPackageVersion {
  version: string;
  sha256: string;
  size_bytes: number;
  signed: boolean;
  created_at: string;
}

export interface ExpertPackageDetail {
  package: ExpertPackage;
  versions: ExpertPackageVersion[];
}

export interface ExpertInstallResult {
  package: string;
  version: string;
  agents: number;
  skills: number;
  installation_id: string;
}

export interface ExpertUninstallResult {
  package: string;
  deleted: string[];
  skipped: string[];
}

export interface TerminalCommandResult {
  command: string;
  status: string;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  stdout_truncated: boolean;
  stderr_truncated: boolean;
  duration_ms: number;
  image: string;
  backend?: "executor" | "host";
}

export interface TerminalSessionCommandResult extends TerminalCommandResult {
  session_id: string;
  cwd: string;
}

/** 终端会话：命令之间共享同一个工作区目录。 */
export interface TerminalSession {
  id: string;
  created_at: number;
  last_active_at: number;
  /** 硬 TTL 到期时间与空闲到期时间（epoch 秒）。 */
  expires_at: number;
  idle_expires_at: number;
  /** 会话当前目录（相对工作区根；空串表示根）。 */
  cwd: string;
  commands: number;
  workspace_bytes: number;
  status: string;
}

/** 会话里跑过的一条命令（历史里只保留截断后的输出）。 */
export interface TerminalSessionCommand {
  command: string;
  cwd: string;
  status: string;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  duration_ms: number;
  at: number;
}

export interface TerminalSessionDetail extends TerminalSession {
  history: TerminalSessionCommand[];
}

export interface TerminalSessionFile {
  path: string;
  size: number;
  is_dir: boolean;
}
