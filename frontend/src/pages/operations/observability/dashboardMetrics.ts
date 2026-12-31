import type {UsageOverview} from "../../../types";
import {type Batch, batchTrend} from "../evaluations/evalTrends";

export function successRate(success: number, total: number) {
  return total ? Math.round((1000 * success) / total) / 10 : null;
}

export function usageTotals(data: UsageOverview) {
  return {
    rate: successRate(data.succeeded, data.succeeded + data.failed),
    tokens: data.runs_with_usage ? data.prompt_tokens + data.completion_tokens : null,
    cost: data.runs_with_cost ? data.cost_micros / 1_000_000 : null,
  };
}

export type ServiceSample = {total: number; failed: number};
export function toolTotals(items: ServiceSample[]) {
  const total = items.reduce((n, item) => n + item.total, 0);
  const failed = items.reduce((n, item) => n + item.failed, 0);
  return {total, failed, rate: successRate(total - failed, total)};
}

export type Job = Batch & {threshold: number; schedule?: string | null};
export type Summary = {id: string; name: string; count: number};
export function evaluationSeries(jobs: Job[], target: Job, count: number) {
  const matching = jobs.filter(
    (j) => j.suite_id === target.suite_id && j.agent_id === target.agent_id && !j.schedule,
  );
  const reference = matching.find(
    (j) =>
      ["passed", "failed"].includes(j.status) &&
      j.results.length === count &&
      !j.results.some((r) => r.failures.includes("execution")) &&
      new Set(j.results.map((r) => r.name)).size === count,
  );
  if (!reference) return [];
  const names = reference.results.map((r) => r.name);
  return batchTrend(matching, target.suite_id, target.agent_id, names)
    .slice(0, 7)
    .map((j) => ({
      ...j,
      rate: successRate(j.passed, count),
      threshold: matching.find((row) => row.id === j.id)?.threshold,
    }));
}
