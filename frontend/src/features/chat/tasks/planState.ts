/**
 * 执行计划的纯解析：把运行事件里的计划负载收敛成界面能直接用的结构。
 *
 * 计划是后端写进事件流的 JSON（`task.goal_plan`），内容由模型生成、
 * 又经过多轮推进改写，所以**不能假设它长得对**：字段可能缺、类型可能错、
 * 阶段可能没有、任务树可能带环或被截断。这里只做收口，不抛异常——
 * 解析不出来就是「没有计划」，界面显示空态，而不是白屏或崩溃。
 */

export type PlanStageStatus = "pending" | "running" | "passed" | "repair" | "blocked" | "skipped";

export type PlanStage = {
  id: string;
  title: string;
  status: PlanStageStatus;
  verdict: string;
  criteria: string[];
  depends_on: string[];
  evidence: string[];
  note: string;
};

export type PlanTreeNode = {
  id: string;
  title: string;
  status: string;
  depends_on: string[];
  criteria: string[];
  children: PlanTreeNode[];
  truncated_depth: boolean;
  truncated_nodes: boolean;
  error: string;
};

export type Plan = {
  goal: string;
  status: string;
  stages: PlanStage[];
  tree: PlanTreeNode | null;
  steps: string[];
  repair_rounds: number;
  limits: {turns: number; cost: number; seconds: number};
};

const STAGE_STATUSES: PlanStageStatus[] = ["pending", "running", "passed", "repair", "blocked", "skipped"];

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asText(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function asTextList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => asText(item)).filter((item) => item.length > 0);
}

function asNumber(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function parseStage(raw: unknown): PlanStage | null {
  const stage = asRecord(raw);
  const title = asText(stage.title);
  const id = asText(stage.id);
  if (!title && !id) return null;
  const status = STAGE_STATUSES.includes(stage.status as PlanStageStatus)
    ? (stage.status as PlanStageStatus)
    : "pending";
  return {
    id: id || title,
    title: title || id,
    status,
    verdict: asText(stage.verdict),
    criteria: asTextList(stage.criteria),
    depends_on: asTextList(stage.depends_on),
    evidence: asTextList(stage.evidence),
    note: asText(stage.note),
  };
}

function parseTreeNode(raw: unknown): PlanTreeNode | null {
  const node = asRecord(raw);
  const id = asText(node.id);
  const title = asText(node.title);
  if (!id && !title) return null;
  const children = Array.isArray(node.children)
    ? node.children
        .map((child) => parseTreeNode(child))
        .filter((child): child is PlanTreeNode => child !== null)
    : [];
  return {
    id: id || title,
    title: title || id,
    status: asText(node.status) || "pending",
    depends_on: asTextList(node.depends_on),
    criteria: asTextList(node.criteria),
    children,
    truncated_depth: node.truncated_depth === true,
    truncated_nodes: node.truncated_nodes === true,
    error: asText(node.error),
  };
}

/** 计划整体状态：与后端 `goal_plan.plan_status` 同一套口径。 */
export function planStatus(stages: PlanStage[]): string {
  if (!stages.length) return "planning";
  const statuses = new Set(stages.map((stage) => stage.status));
  if ([...statuses].every((status) => status === "passed" || status === "skipped")) return "passed";
  if (statuses.has("blocked")) return "blocked";
  if (statuses.has("repair")) return "repair";
  if (statuses.has("running") || statuses.has("passed")) return "executing";
  return "planning";
}

/** 把事件负载解析成计划；没有计划返回 null。 */
export function parsePlan(payload: unknown): Plan | null {
  const record = asRecord(payload);
  const stages = Array.isArray(record.stages)
    ? record.stages.map((stage) => parseStage(stage)).filter((stage): stage is PlanStage => stage !== null)
    : [];
  const tree = parseTreeNode(record.tree);
  const limits = asRecord(record.limits);
  const steps = Array.isArray(record.steps)
    ? [
        ...new Set(
          record.steps
            .map((step) => asText(asRecord(step).title) || asText(step))
            .filter((step) => step.length > 0),
        ),
      ]
    : [];
  const goal = asText(record.goal);
  if (!stages.length && !tree && !goal) return null;
  return {
    goal,
    status: asText(record.status) || planStatus(stages),
    stages,
    tree,
    steps,
    repair_rounds: asNumber(record.repair_rounds),
    limits: {
      turns: asNumber(limits.turns),
      cost: asNumber(limits.cost),
      seconds: asNumber(limits.seconds),
    },
  };
}

/** 进度：按叶子口径算已完成阶段数，避免父分组重复计数。 */
export function planProgress(stages: PlanStage[]): {passed: number; total: number; percent: number} {
  const total = stages.length;
  const passed = stages.filter((stage) => stage.status === "passed" || stage.status === "skipped").length;
  return {passed, total, percent: total ? Math.round((passed / total) * 100) : 0};
}

/** 阶段依赖里还没通过的阶段 id——界面上标出「在等谁」。 */
export function blockingStages(stage: PlanStage, stages: PlanStage[]): string[] {
  const passed = new Set(stages.filter((item) => item.status === "passed").map((item) => item.id));
  return stage.depends_on.filter((id) => !passed.has(id));
}

/** 交接包：目标、已确认成果、未完成步骤、限制。 */
export type Handoff = {
  confirmed: string[];
  remaining: string[];
  remainingTasks: string[];
  nextStage: string;
  limits: {turns: number; cost: number; seconds: number};
};

function titles(items: unknown): string[] {
  if (!Array.isArray(items)) return [];
  return items.map((item) => asText(asRecord(item).title)).filter((item) => item.length > 0);
}

/** 解析交接包；没有内容就返回 null。 */
export function parseHandoff(payload: unknown): Handoff | null {
  const record = asRecord(payload);
  const confirmed = titles(record.confirmed);
  const remaining = titles(record.remaining);
  const remainingTasks = titles(record.remaining_tasks);
  if (!confirmed.length && !remaining.length && !remainingTasks.length) return null;
  const limits = asRecord(record.limits);
  return {
    confirmed,
    remaining,
    remainingTasks,
    nextStage: asText(asRecord(record.next_stage).title),
    limits: {
      turns: asNumber(limits.turns),
      cost: asNumber(limits.cost),
      seconds: asNumber(limits.seconds),
    },
  };
}
