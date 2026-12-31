export type Batch = {
  id: string;
  suite_id: string;
  agent_id: string;
  created_at: string;
  status: string;
  results: {name: string; failures: string[]; model?: string | null; ms?: number | null}[];
};

export function batchTrend(jobs: Batch[], suite: string, agent: string, names: string[]) {
  return jobs
    .filter(
      (j) =>
        j.suite_id === suite &&
        j.agent_id === agent &&
        ["passed", "failed"].includes(j.status) &&
        names.length > 0 &&
        j.results.length === names.length &&
        j.results.every((r, i) => r.name === names[i] && !r.failures.includes("execution")),
    )
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    .map((j) => ({...j, passed: j.results.filter((r) => !r.failures.length).length}));
}

export function batchChanges(current: Batch, base: Batch) {
  return current.results
    .map((r, i) => ({current: r, previous: base.results[i]}))
    .filter(({current, previous}) => current.failures.length || previous.failures.length);
}
