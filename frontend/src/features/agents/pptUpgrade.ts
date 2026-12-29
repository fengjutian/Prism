import type {AgentTool} from "../../types";

type ToolState = Pick<AgentTool, "name" | "enabled" | "allowed" | "policy_blocked" | "missing_dependencies">;

// Older servers may still serve a cached template with only the Office executor.
const localTools = [
  "ppt.create",
  "ppt.read",
  "ppt.review",
  "ppt.redesign",
  "ppt.versions",
  "ppt.rollback",
  "ppt.chart",
  "ppt.table",
  "ppt.picture",
  "ppt.set_notes",
];
const optionalTools = ["office.exec", "media.generate_image"];

export function planPptUpgrade(bound: string[], tools: ToolState[], bundled: string[]) {
  const known = new Map(tools.map((tool) => [tool.name, tool]));
  const wanted = new Set([
    ...localTools,
    ...optionalTools,
    "send_file_to_user",
    ...bundled.filter((name) => name.startsWith("ppt.")),
  ]);
  const absent: string[] = [];
  const blocked: string[] = [];
  const available: string[] = [];
  for (const name of wanted) {
    const tool = known.get(name);
    if (!tool) absent.push(name);
    else if (!tool.enabled || !tool.allowed || tool.policy_blocked || tool.missing_dependencies?.length)
      blocked.push(name);
    else available.push(name);
  }
  // An empty binding allows all policy-approved tools. Never turn a restricted list into that.
  const add = bound.length ? available.filter((name) => !bound.includes(name)) : [];
  const remove = bound.filter((name) => !known.has(name) && optionalTools.includes(name));
  const next = [...bound.filter((name) => !remove.includes(name)), ...add];
  const missingCustom = next.filter((name) => !known.has(name));
  const canApply = !!add.length && !missingCustom.length && next.length <= 50;
  return {available, absent, blocked, add, remove, next, missingCustom, canApply};
}
