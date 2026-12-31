import {inspectSkillsAndMcp, summarizeCalls} from "../../../features/chat/diagnostics/SkillMcpInspector";
import type {Run, RunEvent} from "../../../types";

export function reportedTokens(run: Run) {
  const a = run.prompt_tokens,
    b = run.completion_tokens;
  return a != null && b != null && a >= 0 && b >= 0 && Number.isFinite(a + b) ? a + b : null;
}

export function aggregateRuns(runs: Run[]) {
  const days = new Map<number, {tokens: number; covered: number; total: number}>();
  const errors = new Map<string | null, number>();
  let succeeded = 0,
    failed = 0,
    elapsed = 0,
    timed = 0,
    tokens = 0,
    covered = 0;
  for (const run of runs) {
    if (run.status === "succeeded") succeeded++;
    if (run.status === "failed") {
      failed++;
      const code = run.error_code || null;
      errors.set(code, (errors.get(code) ?? 0) + 1);
    }
    const start = Date.parse(run.started_at);
    const ms = Date.parse(run.finished_at ?? "") - start;
    if (Number.isFinite(ms) && ms >= 0) {
      elapsed += ms;
      timed++;
    }
    const usage = reportedTokens(run);
    if (usage !== null) {
      tokens += usage;
      covered++;
    }
    if (!Number.isFinite(start)) continue;
    const day = new Date(start).setHours(0, 0, 0, 0);
    const point = days.get(day) ?? {tokens: 0, covered: 0, total: 0};
    point.total++;
    if (usage !== null) {
      point.tokens += usage;
      point.covered++;
    }
    days.set(day, point);
  }
  return {
    failed,
    timed,
    covered,
    tokens: covered ? tokens : null,
    rate: succeeded + failed ? Math.round((1000 * succeeded) / (succeeded + failed)) / 10 : null,
    mean: timed ? Math.round(elapsed / timed) : null,
    errors: [...errors].sort((a, b) => b[1] - a[1]),
    days: [...days].sort((a, b) => a[0] - b[0]).slice(-7),
  };
}

export function aggregateMcp(events: RunEvent[]) {
  return Array.from(inspectSkillsAndMcp(events).services, ([server, calls]) => ({
    server,
    ...summarizeCalls(calls),
  })).sort((a, b) => b.failed - a.failed || b.total - a.total);
}
