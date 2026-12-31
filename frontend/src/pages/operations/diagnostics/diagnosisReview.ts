import {api, request} from "../../../api";
import type {Run, RunEvent, UsageBucket} from "../../../types";
import type {Batch} from "../evaluations/evalTrends";

type Target = {agent: string; model: string};
export type Signal = {source: string; before: number} & (
  | ({kind: "duration" | "input"} & Target)
  | ({kind: "tool"; service: string; tool: string} & Target)
  | {kind: "cost"; currency: string}
  | {kind: "quality"; suite: string; agent: string; count: number; indices: number[]}
);
export type Evidence = {after: number; refs: string[]; count: number};
export type Step = {
  at: number;
  status: "confirmed" | "ignored" | "fixed" | "verified" | "unchanged";
  note: string;
  evidence?: Evidence;
};
export type Issue = {signal: Signal; history: Step[]};

export function issueId(s: Signal) {
  return JSON.stringify([
    s.kind,
    s.source,
    s.kind === "tool" ? [s.service, s.tool] : s.kind === "cost" ? s.currency : null,
  ]);
}

export function compareRuns(
  s: Extract<Signal, Target>,
  since: number,
  runs: Run[],
  events: RunEvent[],
): Evidence | null {
  const candidates = runs
    .filter(
      (r) =>
        r.id !== s.source &&
        r.status === "succeeded" &&
        r.agent_id === s.agent &&
        r.model === s.model &&
        Date.parse(r.started_at) > since,
    )
    .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at));
  if (s.kind === "tool") {
    const ids = new Set(candidates.map((r) => r.id));
    const matched = new Map<string, RunEvent>();
    for (const e of events) {
      const p = e.payload;
      if (
        !ids.has(e.run_id) ||
        !Number.isInteger(e.seq) ||
        e.type !== "tool.result" ||
        p.tool !== s.tool ||
        (p.mcp_service ?? "") !== s.service ||
        !["failed", "succeeded"].includes(String(p.status))
      )
        continue;
      matched.set(JSON.stringify([e.run_id, e.seq]), e);
    }
    const calls = [...matched.values()];
    if (calls.length < 3) return null;
    return {
      after: (calls.filter((e) => e.payload.status === "failed").length * 100) / calls.length,
      count: calls.length,
      refs: [...new Set(calls.map((e) => e.run_id))],
    };
  }
  const samples = candidates
    .map((r) => ({
      id: r.id,
      value:
        s.kind === "duration"
          ? Date.parse(r.finished_at ?? "") - Date.parse(r.started_at)
          : (r.prompt_tokens ?? NaN),
    }))
    .filter((x) => Number.isFinite(x.value) && x.value >= 0)
    .slice(0, 3);
  if (samples.length < 3) return null;
  return {
    after: samples.map((x) => x.value).sort((a, b) => a - b)[1],
    refs: samples.map((x) => x.id),
    count: 3,
  };
}

export function compareQuality(
  s: Extract<Signal, {kind: "quality"}>,
  since: number,
  jobs: Batch[],
): Evidence | null {
  const job = jobs
    .filter(
      (j) =>
        j.id !== s.source &&
        j.agent_id === s.agent &&
        j.suite_id === s.suite &&
        Date.parse(j.created_at) > since &&
        ["passed", "failed"].includes(j.status) &&
        j.results.length === s.count &&
        new Set(j.results.map((r) => r.name)).size === s.count &&
        j.results.every((r) => !r.failures.includes("execution")),
    )
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0];
  if (!job) return null;
  return {
    after: s.indices.filter((i) => job.results[i].failures.length).length,
    refs: [job.id],
    count: s.indices.length,
  };
}

export function compareCost(
  s: Extract<Signal, {kind: "cost"}>,
  since: number,
  rows: UsageBucket[],
): Evidence | null {
  const day = [...rows]
    .sort((a, b) => a.key.localeCompare(b.key))
    .slice(1, -1)
    .reverse()
    .find(
      (d) =>
        Date.parse(d.key) > since &&
        d.key > s.source &&
        d.currency === s.currency &&
        d.runs_with_cost >= 3 &&
        Number.isFinite(d.cost_micros) &&
        d.cost_micros >= 0,
    );
  return day
    ? {after: day.cost_micros / day.runs_with_cost / 1e6, refs: [day.key], count: day.runs_with_cost}
    : null;
}

export async function verifySignal(s: Signal, since: number) {
  if (s.kind === "quality") return compareQuality(s, since, await request<Batch[]>("/evaluations/jobs"));
  if (s.kind === "cost") return compareCost(s, since, await api.usageTimeline(30, "day"));
  if (!s.agent || !s.model) return null;
  const runs = await api.runs({limit: 100, offset: 0, agent_id: s.agent, status: "succeeded"});
  const events =
    s.kind === "tool"
      ? await api.runLogs({runId: "", eventType: "tool.result", limit: 200, offset: 0})
      : null;
  return compareRuns(s, since, runs.items, events?.items ?? []);
}

export function readIssues(raw: string | null): Issue[] {
  const issues: Issue[] = JSON.parse(raw ?? "[]");
  if (
    !Array.isArray(issues) ||
    issues.some(
      (i) =>
        !i.signal ||
        typeof i.signal.source !== "string" ||
        !["duration", "input", "tool", "cost", "quality"].includes(i.signal.kind) ||
        (i.signal.kind === "tool" &&
          (typeof i.signal.service !== "string" || typeof i.signal.tool !== "string")) ||
        (i.signal.kind === "quality" && (!Array.isArray(i.signal.indices) || !i.signal.indices.length)) ||
        !Number.isFinite(i.signal.before) ||
        !Array.isArray(i.history) ||
        !i.history.length ||
        i.history.some(
          (step) =>
            !Number.isFinite(step.at) ||
            !["confirmed", "ignored", "fixed", "verified", "unchanged"].includes(step.status) ||
            typeof step.note !== "string" ||
            (step.evidence &&
              (!Number.isFinite(step.evidence.after) ||
                !Number.isInteger(step.evidence.count) ||
                !Array.isArray(step.evidence.refs) ||
                step.evidence.refs.some((ref) => typeof ref !== "string"))),
        ),
    )
  )
    throw new Error("invalid_review");
  return issues;
}
