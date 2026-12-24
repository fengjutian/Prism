import {Button, Disclosure, DisclosureSummary, Select, Table, type TableColumnsType} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../api";
import type {Run, RunEvent} from "../../types";

type Value = string | number | null | undefined;
type Row = {label: string; a: Value; b: Value; delta: string};
type Choice = {value: string; label: string};

export function summarizeRun(run: Run, events: RunEvent[], partial: boolean) {
  const elapsed = Date.parse(run.finished_at ?? "") - Date.parse(run.started_at);
  const tools = new Map<string, {count: number; failed: number}>();
  const codes = new Set<string>();
  let delivery: RunEvent["payload"] | undefined;
  for (const event of events) {
    const p = event.payload;
    if (event.type === "task.delivery") delivery = p;
    if (event.type !== "tool.result" && event.type !== "tool.interrupted") continue;
    if (typeof p.error_code === "string" && p.error_code) codes.add(p.error_code);
    if (typeof p.tool !== "string") continue;
    const stat = tools.get(p.tool) ?? {count: 0, failed: 0};
    stat.count++;
    if (p.status === "failed" || p.status === "error") stat.failed++;
    tools.set(p.tool, stat);
  }
  return {
    run,
    partial,
    tools,
    delivery,
    codes: [...codes].join(", ") || null,
    elapsed: Number.isFinite(elapsed) && elapsed >= 0 ? elapsed : null,
    tokens:
      run.prompt_tokens != null && run.completion_tokens != null
        ? run.prompt_tokens + run.completion_tokens
        : null,
  };
}
type Summary = ReturnType<typeof summarizeRun>;

export async function loadRunSummary(id: string, valid: () => boolean) {
  const run = await request<Run>(`/runs/${encodeURIComponent(id)}`);
  if (!valid() || run.id !== id || !run.finished_at) throw new Error("Run unavailable");
  const first = await api.runEvents(id, {offset: 0, limit: 200});
  const events = [...first.items];
  const total = first.total;
  while (valid() && events.length < Math.min(2000, total) && events.length > 0) {
    const offset = events.length >= 1800 ? Math.max(events.length, total - 200) : events.length;
    const page = await api.runEvents(id, {offset, limit: Math.min(200, 2000 - events.length)});
    if (!page.items.length) break;
    events.push(...page.items);
    if (offset + page.items.length >= total) break;
  }
  if (!valid() || events.some((e) => e.run_id !== id)) throw new Error("Invalid event scope");
  return summarizeRun(run, events, events.length !== total);
}

export function diffRows(left: Summary, right: Summary, en: boolean) {
  const rows: Row[] = [];
  function add(label: string, a: Value, b: Value) {
    const diff = typeof a === "number" && typeof b === "number" ? b - a : null;
    rows.push({label, a, b, delta: diff === null ? "—" : (diff > 0 ? "+" : "") + diff});
  }
  const a = left.run,
    b = right.run;
  add(en ? "Status" : "运行状态", a.status, b.status);
  add(en ? "Model" : "模型", a.model, b.model);
  add(en ? "Time (ms)" : "耗时 (ms)", left.elapsed, right.elapsed);
  add(en ? "Total tokens" : "总 Token", left.tokens, right.tokens);
  add(en ? "Input tokens" : "输入 Token", a.prompt_tokens, b.prompt_tokens);
  add(en ? "Output tokens" : "输出 Token", a.completion_tokens, b.completion_tokens);
  add(en ? "Iterations" : "轮数", a.iterations, b.iterations);
  add(en ? "Tool calls" : "工具调用", a.tool_calls, b.tool_calls);
  add(en ? "Run error" : "运行错误码", a.error_code, b.error_code);
  add(en ? "Tool errors" : "工具错误码", left.codes, right.codes);
  function report(s: Summary, key: string) {
    const v = s.delivery?.[key];
    if (Array.isArray(v)) return v.filter((x) => typeof x === "string").join(", ") || null;
    return typeof v === "string" || typeof v === "number" ? v : null;
  }
  for (const [key, zh, eng] of [
    ["status", "交付状态", "Delivery"],
    ["reasons", "交付缺口", "Gaps"],
    ["checks", "检查次数", "Checks"],
    ["repairs", "修正次数", "Repairs"],
    ["pending", "待办项", "Pending"],
    ["artifacts", "已验证产物", "Verified artifacts"],
  ]) {
    add(en ? eng : zh, report(left, key), report(right, key));
  }
  for (const tool of new Set([...left.tools.keys(), ...right.tools.keys()])) {
    for (const key of ["count", "failed"] as const) {
      const metric = (s: Summary) => (s.partial ? null : (s.tools.get(tool)?.[key] ?? 0));
      add(
        tool + " · " + (key === "count" ? (en ? "Results" : "结果数") : en ? "Failed" : "失败数"),
        metric(left),
        metric(right),
      );
    }
  }
  return rows;
}

function Comparison({a, b, en}: {a: string; b: string; en: boolean}) {
  const [pair, setPair] = useState<[Summary, Summary]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    const valid = () => active;
    Promise.all([loadRunSummary(a, valid), loadRunSummary(b, valid)])
      .then((result) => {
        if (active) setPair(result);
      })
      .catch(() => {
        if (active) setFailed(true);
        active = false;
      });
    return () => {
      active = false;
    };
  }, [a, b]);
  if (failed)
    return (
      <small role="alert">
        {en ? "Could not load both runs. Try again." : "无法读取两次运行，请重新对比。"}
      </small>
    );
  if (!pair) return <small role="status">{en ? "Comparing…" : "正在对比…"}</small>;
  const columns: TableColumnsType<Row> = [
    {title: en ? "Metric" : "指标", dataIndex: "label"},
    ...(["a", "b", "delta"] as const).map((key) => ({
      title: key === "delta" ? "B − A" : key.toUpperCase(),
      dataIndex: key,
      render: (v: Value) => <span style={{overflowWrap: "anywhere"}}>{v ?? "—"}</span>,
    })),
  ];
  return (
    <>
      {pair.some((s) => s.partial) && (
        <small role="status">
          {en
            ? "Partial events. Tool counts unavailable for truncated runs."
            : "仅展示部分事件，截断运行的工具分项不计数。"}
        </small>
      )}
      <Table<Row>
        size="small"
        rowKey="label"
        columns={columns}
        dataSource={diffRows(pair[0], pair[1], en)}
        aria-label={en ? "Run comparison" : "运行对比结果"}
      />
    </>
  );
}

export function RunDiff({items, en}: {items: Run[]; en: boolean}) {
  const [a, setA] = useState<Choice>();
  const [b, setB] = useState<Choice>();
  const [revision, refresh] = useState(0);
  const choices = items
    .filter((r) => r.finished_at)
    .map((r) => ({
      value: r.id,
      label: [
        new Date(r.started_at).toLocaleString(en ? "en-GB" : "zh-CN"),
        r.model,
        r.status,
        r.id.slice(-8),
      ].join(" · "),
    }));
  return (
    <Disclosure>
      <DisclosureSummary>{en ? "Compare runs" : "运行对比"} · Run Diff</DisclosureSummary>
      <small>
        {en
          ? "Choose completed runs. Selections persist across pages."
          : "选择已结束的运行，可跨页选择。差值为 B 减 A。"}
      </small>
      {[a, b].map((choice, i) => {
        const label = i === 0 ? (en ? "Baseline A" : "基准 A") : en ? "Comparison B" : "对比 B";
        const options = choices.filter((c) => c.value !== (i === 0 ? b : a)?.value);
        if (choice && !options.some((c) => c.value === choice.value)) options.unshift(choice);
        return (
          <div key={label}>
            <small>{label}</small>
            <Select
              aria-label={label}
              style={{width: "100%"}}
              options={options}
              value={choice?.value}
              placeholder={label}
              onChange={(value) => {
                (i === 0 ? setA : setB)(options.find((c) => c.value === value));
                refresh(0);
              }}
            />
          </div>
        );
      })}
      <div className="chat-tools-nav">
        <Button size="small" disabled={!a || !b} onClick={() => refresh((n) => n + 1)}>
          {en ? "Compare" : "开始对比"}
        </Button>
        <Button
          size="small"
          disabled={!a && !b}
          onClick={() => {
            setA(b);
            setB(a);
            refresh(0);
          }}
        >
          {en ? "Swap" : "交换 A/B"}
        </Button>
      </div>
      {revision > 0 && a && b && <Comparison key={revision} a={a.value} b={b.value} en={en} />}
    </Disclosure>
  );
}
