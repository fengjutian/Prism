export interface Agent { id:string; name:string; description:string|null; system_prompt:string; model:string; skill_names:string[]; created_at:string; updated_at:string }

/**
 * Agent 的一个配置版本。
 *
 * 列表接口**不含** `snapshot`——用不上正文还占带宽；要看正文去取详情。
 * `changed` 是这一版相对上一版改了哪些字段，让版本列表读起来像变更日志。
 */
export interface AgentVersion {
 id:string; agent_id:string; version:number; label:string|null;
 source:"auto"|"manual"; changed:string[]; created_by:string|null; created_at:string;
 /** Agent 现在就是这一版。回滚不新增版本，所以回滚后最后一版不再等于当前状态。 */
 is_current:boolean;
}

/** 版本详情：带快照全文。 */
export interface AgentVersionDetail extends AgentVersion {
 snapshot:{ name:string; description:string|null; system_prompt:string; model:string; skill_names:string[] };
}

/** 回滚结果：必须报告改了哪些字段，否则用户只能自己对比前后两个 Agent。 */
export interface AgentRestoreResult {
 agent:Agent; restored_version:number; changed_fields:string[];
}

/**
 * 技能：被 Agent 按**名称**引用的一段指令包。
 *
 * 名称创建后不可改——改名会让所有引用它的 Agent 断链，而断链在运行时是
 * "静默跳过"，用户很难察觉。名字只允许用小写字母、数字、`.`、`-`、`_`。
 */
export interface Skill {
 id:string; name:string; description:string; instructions:string;
 enabled:boolean; created_at:string; updated_at:string;
}

/** 谁在引用这个技能。删除之前必须能看见，否则用户只能在点完删除才吃 409。 */
export interface SkillReferences {
 skill:string; agents:{id:string; name:string}[];
}

/**
 * 一条斜杠命令。
 *
 * `action` 决定它**在哪儿执行**：`client` 的在浏览器里就地执行（不发请求），
 * `server` 的要回服务端取数据。分清这两者，用户才知道一条命令会不会联网。
 */
export interface SlashCommand {
 name:string; command:string; aliases:string[];
 usage:string; description:string; category:string;
 action:"client"|"server"; handler:string;
}

/** 命令目录。 */
export interface SlashCommandList { commands:SlashCommand[] }

/** 服务端命令的执行结果：`content` 给人看，`data` 给程序用。 */
export interface SlashExecuteResult {
 command:string; title:string; content:string; data:Record<string,unknown>|null;
}
export interface Conversation { id:string; agent_id:string; title:string; mode:string; created_at:string; updated_at:string }
export interface Message { id:string; conversation_id:string; role:"system"|"user"|"assistant"; content:string; created_at:string }

/**
 * 聊天附件：只存解析后的文本，不存原始文件。
 * `message_id` 为空表示还没被任何消息引用。
 */
export interface MessageAttachment {
 id:string; conversation_id:string; message_id:string|null;
 filename:string; bytes:number; chars:number; created_at:string;
}

/** 一条搜索命中。`kind` 决定前端跳到哪个视图。 */
export interface SearchHit {
 kind:string; id:string; title:string; snippet:string;
 conversation_id:string|null; agent_id:string|null; knowledge_base_id:string|null;
 created_at:string|null; score:number;
}

/**
 * 搜索结果。
 * `truncated=true` 表示"还有更多结果没显示"，不是"这就是全部"。
 */
export interface SearchResponse {
 query:string; hits:SearchHit[]; total:number; truncated:boolean; limit:number;
}

/**
 * 附件分段标记。
 *
 * 后端把附件正文拼在用户提问前面，格式固定为：
 *   [附件: 文件名]\n<附件正文>\n\n<用户正文>
 *
 * **这里只做样式化，不做结构切分。** 附件正文本身可能含有换行、也可能含有
 * 看起来像标记的行；真去解析块边界就会踩「用户正文从哪开始」这个说不清的问题。
 * 前端只把标记行单独渲染成一行标题，判错最多是样式难看，不会把内容拆坏。
 */
export const ATTACHMENT_BLOCK_RE = /^\[附件: ([^\]\n]+)\]$/;

/** 消息正文渲染用的分段：一行附件标记，或一行普通文本。 */
export type MessageLine = {kind:"attachment"; filename:string} | {kind:"text"; text:string};

/** 把消息正文逐行拆开，标记行单独成段。 */
export function splitMessageLines(content:string):MessageLine[]{
 const lines:MessageLine[] = [];
 for(const line of content.split("\n")){
  const matched = ATTACHMENT_BLOCK_RE.exec(line);
  if(matched) lines.push({kind:"attachment", filename:matched[1]});
  else lines.push({kind:"text", text:line});
 }
 return lines;
}

/** 列表接口的统一分页信封。 */
export interface Page<T> { items:T[]; total:number; limit:number; offset:number }

/** 错误响应信封：code 稳定可分支，request_id 用于对照后端日志。 */
export interface ApiErrorBody { error:{ code:string; message:string; request_id?:string; details?:unknown } }

export interface SendMessageResponse { run_id:string; user_message:Message; assistant_message:Message }

/** 当前身份：用于决定界面显示哪些操作（真正的校验仍在服务端）。 */
export interface Me { key_id:string; name:string; role:string; permissions:string[] }

export interface Tool {
 id:string; name:string; description:string;
 input_schema:Record<string,unknown>;
 permissions:string[]; timeout_seconds:number;
 execution_type:"builtin"|"executor"|string; enabled:boolean;
 config?:Record<string,unknown>|null;
 created_at:string; updated_at:string;
}

/** 某个 Agent 视角下的工具可用性。 */
export interface AgentTool {
 name:string; description:string; execution_type:string;
 enabled:boolean; allowed:boolean; reason:string;
}

/** 插件目录里已发现的一个插件。 */
export interface Plugin {
 name:string; description:string; version:string;
 input_schema:Record<string,unknown>;
 permissions:string[]; timeout_seconds:number;
 read_only:boolean; requires_approval:boolean;
 /** 本租户是否已经把它注册成工具。 */
 installed:boolean;
}

export interface PolicyRule {
 id:string; agent_id:string|null; tool_name:string;
 effect:"allow"|"deny"|string; priority:number; enabled:boolean;
 note:string|null; created_at:string;
}

export interface AuditLog {
 id:string; run_id:string|null; request_id:string|null;
 actor:string; action:string; resource:string;
 decision:string|null; reason:string|null;
 detail:Record<string,unknown>|null; created_at:string;
}

/**
 * 审计哈希链的校验结果。
 *
 * `valid=false` 表示**记录被改过或删过**——这是合规上最要紧的一条信息，
 * 必须摆在界面上，而不是只藏在 API 里。
 */
export interface AuditVerify {
 valid:boolean; checked:number; legacy:number;
 broken_at:number|null; reason:string|null;
}

export interface Run {
 id:string; agent_id:string|null; conversation_id:string|null; key_id:string|null;
 status:"running"|"succeeded"|"failed"|string;
 model:string|null; iterations:number; tool_calls:number;
 prompt_chars:number; answer_chars:number;
 error_code:string|null; error_message:string|null;
 started_at:string; finished_at:string|null;
}

export interface RunEvent {
 id:string; run_id:string; seq:number; type:string;
 payload:Record<string,unknown>; created_at:string;
}

/** 一次模型请求前的上下文占用分解（字符口径，与后端 ContextBreakdown 一致）。 */
export interface ContextBreakdown {
 budget_chars:number; used_chars:number; system_chars:number;
 agent_prompt_chars:number; skills_chars:number; mode_hint_chars:number;
 memory_chars:number; summary_chars:number; history_chars:number;
 tool_result_chars:number; overhead_chars:number; tool_spec_chars:number;
 kept_messages:number; dropped_messages:number; truncated_newest:boolean;
 system_parts_known:boolean; over_budget:boolean; request_chars:number;
}

/** 一次上下文裁剪（工具循环超预算时触发）。 */
export interface ContextTrim {
 stage:string;
 dropped_tool_groups?:number;
 truncated_tool_results?:number;
 dropped_history_messages?:number;
 saved_chars?:number;
 used_chars?:number;
 max_chars?:number;
 still_over_budget?:boolean;
}

export interface Tenant {
 id:string; name:string; status:"active"|"disabled"|string; created_at:string;
}

export interface Membership {
 id:string; subject:string; role:"admin"|"developer"|"viewer"|string; created_at:string;
}

export interface Memory {
 id:string; agent_id:string|null; content:string; tags:string[];
 source_conversation_id:string|null; created_at:string;
}

export interface Approval {
 id:string; run_id:string; tool_name:string; call_id:string|null;
 arguments:Record<string,unknown>; status:string; decided_by:string|null;
 reason:string|null; created_at:string; decided_at:string|null;
}

export interface CronJob {
 id:string; agent_id:string; conversation_id:string|null; name:string; prompt:string;
 schedule:string; enabled:boolean; next_run_at:string; last_run_at:string|null;
 last_status:string|null; last_error:string|null; created_at:string;
}

/** 知识库：文档集合，检索单位是块（chunk）而不是整篇文档。 */
export interface KnowledgeBase {
 id:string; name:string; description:string;
 embedding_model:string; chunk_count:number; created_at:string;
}

/** 文档元信息；原文不随列表返回，避免一次拉回全部正文。 */
export interface KnowledgeDocument {
 id:string; knowledge_base_id:string; name:string;
 chunk_count:number; created_at:string;
}

export interface KnowledgeSearchHit {
 document:string; seq:number; score:number; text:string;
}

export interface KnowledgeSearchResponse {
 hits:KnowledgeSearchHit[]; count:number;
}

/** 用量报表：窗口内的总量指标。 */
export interface UsageOverview {
 days:number; runs:number; succeeded:number; failed:number; running:number;
 tool_calls:number; prompt_chars:number; answer_chars:number; errors:number;
 avg_duration_ms:number; agents:number; models:number; tools:number;
 daily_run_quota:number;
 // token 口径：模型上报才计入
 prompt_tokens:number; completion_tokens:number;
 // 上报了 token 的运行数与占比——token 合计的覆盖范围
 runs_with_usage:number; usage_coverage:number;
}

/** 用量报表：时间桶上的一格。 */
export interface UsageBucket {
 key:string; runs:number; succeeded:number; failed:number; running:number;
 tool_calls:number; prompt_chars:number; answer_chars:number; errors:number;
 avg_duration_ms:number;
 prompt_tokens:number; completion_tokens:number;
 runs_with_usage:number; usage_coverage:number;
}

/** 用量报表：维度分解上的一项（label 是给人看的名字）。 */
export interface UsageBreakdown extends UsageBucket { label:string }

/**
 * 隔离执行器的文件产物索引。
 * 列表不返回文件内容，下载走 /artifacts/{id}/download。
 */
export interface Artifact {
 id:string; invocation_id:string; run_id:string; tool_name:string;
 path:string; size_bytes:number; sha256:string; created_at:string;
}
