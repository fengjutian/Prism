import {request} from "../../../api";
import type {Agent, AgentTool} from "../../../types";

export interface PlanInput {
  packages?: string[];
  excluded?: string[];
  mode?: "auto" | "review" | "pinned";
  template?: {slug: string; locale: string; version: string};
  tool_names?: string[];
}
export type SyncRequest = PlanInput & {revision: string};
export interface ToolPlan {
  revision: string;
  current_version: string;
  version: string;
  packages: Record<string, string[]>;
  labels: Record<string, string>;
  record: {packages: string[]; mode: NonNullable<PlanInput["mode"]>; excluded: string[]; manual: string[]};
  invalid: boolean;
  missing_packages: string[];
  next: string[];
  added: string[];
  removed: string[];
  limit: number;
}
export function getPlan(id: string, input: PlanInput) {
  return request<ToolPlan>(`/agents/${encodeURIComponent(id)}/capability-plan`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}
export function diagnose(agent: Agent, tools: AgentTool[], wanted: string[]) {
  const known = new Map(tools.map((tool) => [tool.name, tool]));
  const bindings = new Set(agent.tool_names);
  const all = agent.tool_scope === "all_allowed";
  const names = new Set([...wanted, ...(all ? known.keys() : bindings)]);
  return Array.from(names, (name) => {
    const tool = known.get(name);
    const bound = all || (agent.tool_scope === "allowlist" && bindings.has(name));
    const enabled = !!tool?.enabled;
    const allowed = !!tool?.allowed && !tool.policy_blocked;
    const dependencies = tool?.missing_dependencies ?? [];
    const ready = enabled && !dependencies.length && !tool?.policy_blocked;
    return {
      name,
      bound,
      enabled,
      allowed,
      dependencies,
      missing: !tool,
      approval: !!tool?.requires_approval,
      available: bound && ready && allowed && tool?.available !== false,
      grantable: ready && !allowed && agent.tool_scope !== "none",
      bindable: ready && allowed && !bound && agent.tool_scope === "allowlist",
      reasons: tool?.blocking_reasons ?? [],
      reason: tool?.reason,
    };
  });
}
