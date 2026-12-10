import type {Agent, QuickPrompt} from "../../types";
import {DEFAULT_SYSTEM_PROMPT} from "../../shared/defaultPrompt";

export interface StudioDraft {
  name: string;
  description: string;
  model: string;
  system_prompt: string;
  skill_names: string[];
  secret_names: string[];
  /** 呈现层：聊天空态的欢迎语与快捷提示，不进版本快照。 */
  welcome_message: string;
  quick_prompts: QuickPrompt[];
  /** 语义缓存：按 Agent opt-in，默认关；与版本快照无关。 */
  semantic_cache_enabled: boolean;
  directory_guard_enabled: boolean;
  local_directory_access: NonNullable<Agent["local_directory_access"]>;
}

/** 把 Agent 转成可编辑草稿；新建/切换 Agent 时都从同一处生成，避免两套默认值。 */
export function draftFromAgent(agent: Agent | null): StudioDraft {
  return {
    name: agent?.name ?? "",
    description: agent?.description ?? "",
    model: agent?.model ?? "",
    system_prompt: agent?.system_prompt ?? DEFAULT_SYSTEM_PROMPT,
    skill_names: [...(agent?.skill_names ?? [])],
    secret_names: [...(agent?.secret_names ?? [])],
    welcome_message: agent?.welcome_message ?? "",
    quick_prompts: (agent?.quick_prompts ?? []).map((item) => ({
      title: item.title ?? "",
      prompt: item.prompt ?? "",
      ...(item.icon !== undefined ? {icon: item.icon} : {}),
      ...(item.color !== undefined ? {color: item.color} : {}),
    })),
    semantic_cache_enabled: agent?.semantic_cache_enabled ?? false,
    directory_guard_enabled: agent?.directory_guard_enabled ?? false,
    local_directory_access: agent?.local_directory_access ?? "deny",
  };
}

/** 草稿与已保存配置的差异字段（中文标签），用于「未保存」提示与体积很小的测试。 */
export function draftDiff(draft: StudioDraft, agent: Agent | null): string[] {
  if (!agent) return [];
  const changed: string[] = [];
  if (draft.name.trim() !== agent.name) changed.push("名称");
  if (draft.description.trim() !== (agent.description ?? "")) changed.push("描述");
  if (draft.model.trim() !== agent.model) changed.push("模型");
  if (draft.system_prompt !== agent.system_prompt) changed.push("系统提示词");
  if (draft.directory_guard_enabled !== (agent.directory_guard_enabled ?? false)) changed.push("目录隔离");
  if (draft.local_directory_access !== (agent.local_directory_access ?? "deny")) changed.push("本地目录权限");
  if (!sameSet(draft.skill_names, agent.skill_names)) changed.push("技能");
  if (!sameSet(draft.secret_names, agent.secret_names ?? [])) changed.push("凭据");
  if (draft.welcome_message.trim() !== (agent.welcome_message ?? "")) changed.push("欢迎语");
  if (promptSignature(draft.quick_prompts) !== promptSignature(agent.quick_prompts ?? [])) {
    changed.push("快捷提示");
  }
  if (draft.semantic_cache_enabled !== (agent.semantic_cache_enabled ?? false)) {
    changed.push("语义缓存");
  }
  return changed;
}

/** 只比较会落库的四个字段；缺省 icon/color 与空串等价，改不改样式不算内容变化。 */
function promptSignature(prompts: QuickPrompt[]): string {
  return JSON.stringify(prompts.map((item) => [item.title, item.prompt, item.icon ?? "", item.color ?? ""]));
}

function sameSet(left: string[], right: string[]): boolean {
  if (left.length !== right.length) return false;
  const set = new Set(right);
  return left.every((item) => set.has(item));
}
