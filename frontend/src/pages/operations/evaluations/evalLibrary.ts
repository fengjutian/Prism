import {api, request} from "../../../api";
import type {Run} from "../../../types";

type Expectations = {
  contains?: string[];
  not_contains?: string[];
  run_status?: string;
  min_tool_calls?: number;
  max_tool_calls?: number;
  max_duration_ms?: number;
};
export type EvaluationCase = {name: string; prompt: string; expect: Expectations; allow_tools?: never[]};
export type Suite = {name: string; description?: string; cases: EvaluationCase[]};
export type Version = {id: string; created: string; suite: Suite};
export type Outcome = {
  name: string;
  runId?: string;
  ms: number;
  failures: (keyof Expectations | "execution")[];
};
export type Report = {
  id: string;
  version: string;
  suite: string;
  agent: string;
  created: string;
  total: number;
  threshold: number;
  results: Outcome[];
};
type Library = {versions: Version[]; reports: Report[]};

function shape(value: unknown, keys: string[]): value is Record<string, unknown> {
  return (
    !!value &&
    typeof value === "object" &&
    !Array.isArray(value) &&
    Object.keys(value).every((key) => keys.includes(key))
  );
}
function text(value: unknown, max: number): value is string {
  return typeof value === "string" && !!value.trim() && value.length <= max;
}
function validCase(item: unknown) {
  if (
    !shape(item, ["name", "prompt", "expect", "allow_tools"]) ||
    !text(item.name, 80) ||
    !text(item.prompt, 30000)
  )
    return false;
  if (item.allow_tools !== undefined && (!Array.isArray(item.allow_tools) || item.allow_tools.length))
    return false;
  const e = item.expect;
  if (
    !shape(e, [
      "contains",
      "not_contains",
      "run_status",
      "min_tool_calls",
      "max_tool_calls",
      "max_duration_ms",
    ])
  )
    return false;
  if (e.run_status !== undefined && e.run_status !== "succeeded") return false;
  for (const list of [e.contains, e.not_contains]) {
    if (list !== undefined && (!Array.isArray(list) || !list.every((s) => text(s, 30000)))) return false;
  }
  for (const n of [e.min_tool_calls, e.max_tool_calls, e.max_duration_ms]) {
    if (n !== undefined && (typeof n !== "number" || !Number.isSafeInteger(n) || n < 0)) return false;
  }
  if (
    typeof e.min_tool_calls === "number" &&
    typeof e.max_tool_calls === "number" &&
    e.min_tool_calls > e.max_tool_calls
  )
    return false;
  return (
    !!e.run_status ||
    (Array.isArray(e.contains) && e.contains.length > 0) ||
    (Array.isArray(e.not_contains) && e.not_contains.length > 0) ||
    e.max_duration_ms !== undefined ||
    e.max_tool_calls !== undefined ||
    e.min_tool_calls !== undefined
  );
}
export function parseSuite(raw: string): Suite | null {
  try {
    if (raw.length > 500000) return null;
    const s: unknown = JSON.parse(raw);
    if (!shape(s, ["name", "description", "tools", "cases"]) || !text(s.name, 80)) return null;
    if (s.description !== undefined && typeof s.description !== "string") return null;
    if (s.tools !== undefined && (!Array.isArray(s.tools) || s.tools.length)) return null;
    if (!Array.isArray(s.cases) || !s.cases.length || s.cases.length > 50 || !s.cases.every(validCase))
      return null;
    if (new Set(s.cases.map((c) => c.name.trim())).size !== s.cases.length) return null;
    return s as Suite;
  } catch {
    return null;
  }
}
const key = (owner: string) => `prism:eval:v1:${encodeURIComponent(owner)}`;
export function readLibrary(owner: string): Library {
  if (!owner) throw new Error("owner");
  const raw = localStorage.getItem(key(owner));
  if (!raw) return {versions: [], reports: []};
  const data: Library = JSON.parse(raw);
  if (
    !Array.isArray(data.versions) ||
    !Array.isArray(data.reports) ||
    data.versions.some((v) => !parseSuite(JSON.stringify(v.suite))) ||
    data.reports.some((r) => !Array.isArray(r.results))
  )
    throw new Error("invalid library");
  return data;
}
export function updateLibrary(owner: string, change: (data: Library) => Library) {
  const data = change(readLibrary(owner));
  localStorage.setItem(key(owner), JSON.stringify(data));
  return data;
}
export function saveVersion(owner: string, raw: string) {
  const suite = parseSuite(raw);
  if (!suite) throw new Error("invalid suite");
  const version = {id: crypto.randomUUID(), created: new Date().toISOString(), suite};
  return updateLibrary(owner, (data) => ({...data, versions: [version, ...data.versions]}));
}
export function gate(report: Report) {
  const passed = report.results.filter((r) => !r.failures.length).length;
  const complete = report.results.length === report.total;
  const errors = report.results.some((r) => r.failures.includes("execution"));
  return {
    passed,
    complete,
    ok: complete && !errors && report.total > 0 && passed * 100 >= report.total * report.threshold,
  };
}
export function compareReports(before: Report, after: Report) {
  const left = new Map(before.results.map((r) => [r.name, r]));
  const right = new Map(after.results.map((r) => [r.name, r]));
  return Array.from(new Set([...left.keys(), ...right.keys()]), (name) => {
    const a = left.get(name),
      b = right.get(name);
    const change = !a
      ? "added"
      : !b
        ? "removed"
        : !!a.failures.length === !!b.failures.length
          ? "same"
          : b.failures.length
            ? "worse"
            : "better";
    return {name, change, delta: a && b ? b.ms - a.ms : null} as const;
  });
}

export async function evaluateCase(
  agentId: string,
  item: EvaluationCase,
  active: () => boolean,
): Promise<Outcome> {
  let start = performance.now();
  let runId: string | undefined;
  try {
    const c = await api.createConversation(agentId, "ask");
    if (!active() || c.mode !== "ask" || c.agent_id !== agentId) throw new Error("scope");
    start = performance.now();
    const result = await api.sendMessage(c.id, item.prompt);
    const ms = Math.round(performance.now() - start);
    runId = result.run_id;
    if (!runId || !result.assistant_message || !active()) throw new Error("missing result");
    const run = await request<Run>(`/runs/${encodeURIComponent(runId)}`);
    if (
      run.id !== runId ||
      run.conversation_id !== c.id ||
      run.agent_id !== agentId ||
      run.status !== "succeeded"
    )
      throw new Error("run");
    const answer = result.assistant_message.content;
    const e = item.expect;
    const failures: Outcome["failures"] = [];
    if (e.contains?.some((s) => !answer.includes(s))) failures.push("contains");
    if (e.not_contains?.some((s) => answer.includes(s))) failures.push("not_contains");
    if (e.min_tool_calls !== undefined && run.tool_calls < e.min_tool_calls) failures.push("min_tool_calls");
    if (e.max_tool_calls !== undefined && run.tool_calls > e.max_tool_calls) failures.push("max_tool_calls");
    if (e.max_duration_ms !== undefined && ms > e.max_duration_ms) failures.push("max_duration_ms");
    return {name: item.name, runId, ms, failures};
  } catch {
    return {name: item.name, runId, ms: Math.round(performance.now() - start), failures: ["execution"]};
  }
}
