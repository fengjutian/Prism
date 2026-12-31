import type {Run, RunEvent, UsageBucket} from "../../../types";

function median(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export function costSignal(rows: UsageBucket[]) {
  const complete = [...rows].sort((a, b) => a.key.localeCompare(b.key)).slice(1, -1);
  const day = complete.pop();
  if (!day || day.runs_with_cost < 3 || !day.currency) return null;
  const previous = complete.filter((d) => d.currency === day.currency && d.runs_with_cost >= 3);
  if (previous.length < 3) return null;
  const mean = (d: UsageBucket) => d.cost_micros / d.runs_with_cost / 1e6;
  const baseline = median(previous.map(mean));
  return {
    day,
    baseline,
    average: mean(day),
    days: previous.length,
    high: baseline > 0 && mean(day) >= 2 * baseline,
  };
}

function measure(run: Run, kind: "duration" | "input") {
  if (kind === "input") return run.prompt_tokens ?? NaN;
  return Date.parse(run.finished_at ?? "") - Date.parse(run.started_at);
}

export function unusualRuns(runs: Run[], kind: "duration" | "input") {
  const valid = runs.filter(
    (r) =>
      r.status === "succeeded" &&
      r.model &&
      r.agent_id &&
      Number.isFinite(measure(r, kind)) &&
      measure(r, kind) >= 0,
  );
  return valid
    .flatMap((run) => {
      const value = measure(run, kind);
      if (value < (kind === "duration" ? 10000 : 4000)) return [];
      const peers = valid.filter(
        (r) => r.id !== run.id && r.model === run.model && r.agent_id === run.agent_id,
      );
      if (peers.length < 4) return [];
      const baseline = median(peers.map((r) => measure(r, kind)));
      return value > baseline && value >= baseline * 3 ? [{run, value, baseline, count: peers.length}] : [];
    })
    .sort((a, b) => b.value - a.value);
}

export function repeatedTools(runs: Run[], events: RunEvent[]) {
  const visible = new Map(runs.map((r) => [r.id, r]));
  const groups = new Map<
    string,
    {run: Run; tool: string; service: string; name: string; seq: Set<number>; failed: number}
  >();
  for (const e of events) {
    const run = visible.get(e.run_id);
    const {tool, status, mcp_service: service} = e.payload;
    if (
      !run ||
      e.type !== "tool.result" ||
      !Number.isInteger(e.seq) ||
      typeof tool !== "string" ||
      !tool.trim() ||
      (status !== "succeeded" && status !== "failed")
    )
      continue;
    const name = typeof service === "string" ? service : "";
    const key = JSON.stringify([run.id, name, tool]);
    const group = groups.get(key) ?? {
      run,
      service: name,
      name: tool,
      tool: name ? `${name} / ${tool}` : tool,
      seq: new Set<number>(),
      failed: 0,
    };
    if (group.seq.has(e.seq)) continue;
    group.seq.add(e.seq);
    if (status === "failed") group.failed++;
    groups.set(key, group);
  }
  return [...groups.values()]
    .filter((g) => g.seq.size >= 3 && g.failed >= 2)
    .sort((a, b) => b.failed - a.failed);
}
