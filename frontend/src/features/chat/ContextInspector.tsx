import {Button, Disclosure, DisclosureSummary, Progress, Tag} from "@prism/ui";
import {useState} from "react";
import type {RunEvent} from "../../types";

type Unit = "tokens" | "chars";
const parts = [
  ["system", "系统提示与注入", "System & injections"],
  ["history", "对话历史", "History"],
  ["tool_result", "工具结果", "Tool results"],
  ["overhead", "结构开销", "Overhead"],
  ["tool_spec", "工具定义", "Tool definitions"],
] as const;
const systemParts = [
  ["skills", "技能", "Skills"],
  ["memory", "记忆", "Memory"],
  ["summary", "摘要", "Summary"],
] as const;
const pageSize = 6;
function count(value: unknown) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}
function fields(value: unknown) {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function contextSeries(events: RunEvent[], unit: Unit) {
  let previous: number | null = null;
  let source: unknown;
  return events.flatMap((event, index) => {
    if (event.type !== "model.request") return [];
    const context = fields(event.payload.context);
    const repeat = fields(event.payload.repeated_tool_content);
    const metric = (key: string) => count(context[`${key}_${unit}`]);
    const total = metric("request");
    const delta =
      previous !== null && total !== null && (unit === "chars" || source === context.token_source)
        ? total - previous
        : null;
    source = context.token_source;
    previous = total;
    return [{event, index, total, delta, context, metric, repeat, round: count(event.payload.iteration)}];
  });
}

export function ContextInspector({
  events,
  en,
  jump,
}: {
  events: RunEvent[];
  en: boolean;
  jump: (index: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [choice, choose] = useState<Unit>();
  const [selected, select] = useState<number>();
  const hasTokens = events.some(
    (e) => e.type === "model.request" && count(fields(e.payload.context).request_tokens) !== null,
  );
  const unit = choice ?? (hasTokens ? "tokens" : "chars");
  const rows = contextSeries(events, unit);
  const [changePage, setChangePage] = useState(0);
  if (!rows.length) return null;
  const changes = events.flatMap((event, index) =>
    event.type === "context.compressed" || event.type === "context.trimmed" ? [{event, index}] : [],
  );
  const current = Math.min(selected ?? rows.length - 1, rows.length - 1);
  const start = Math.floor(current / pageSize) * pageSize;
  const row = rows[current];
  const peak = rows.reduce((max, r) => Math.max(max, r.total ?? 0), 0);
  const over = rows.filter((r) => r.context.over_budget === true).length;
  const lastChange = Math.max(0, Math.ceil(changes.length / pageSize) - 1);
  const page = Math.min(changePage, lastChange);
  const fmt = (value: number | null) => (value === null ? "—" : value.toLocaleString(en ? "en-US" : "zh-CN"));
  const chars = en ? "chars" : "字符";
  const tokens = en ? "Estimated tokens" : "估算 Token";
  const segments = row.context.system_parts_known === true ? [...parts, ...systemParts] : parts;
  return (
    <Disclosure onToggle={(e) => setOpen(e.currentTarget.open)}>
      <DisclosureSummary>
        {en ? "Context inspector" : "上下文透视镜"} · {rows.length} {en ? "requests" : "次请求"}
        {over > 0 && ` · ${en ? "Over budget" : "超预算"} ${over}`}
      </DisclosureSummary>
      {open && (
        <>
          <div className="chat-tools-nav">
            <strong>{unit === "tokens" ? tokens : chars}</strong>
            {hasTokens && (
              <Button size="small" onClick={() => choose(unit === "chars" ? "tokens" : "chars")}>
                {unit === "tokens" ? (en ? "Show characters" : "查看字符") : tokens}
              </Button>
            )}
          </div>
          <small>
            {en ? "Request size relative to peak" : "请求量相对峰值"} ·{" "}
            {fmt(rows.some((r) => r.total !== null) ? peak : null)}
          </small>
          {rows.slice(start, start + pageSize).map((r, i) => (
            <div
              key={r.index}
              style={{
                display: "grid",
                gridTemplateColumns: "auto 1fr auto",
                alignItems: "center",
                gap: 6,
                marginBlock: 4,
              }}
            >
              <Button
                size="small"
                type={current === start + i ? "primary" : "default"}
                aria-pressed={current === start + i}
                onClick={() => select(start + i)}
              >
                {en ? "Turn" : "轮次"} {r.round ?? "—"} · #{r.event.seq}
              </Button>
              {r.total === null ? (
                <span />
              ) : (
                <Progress size="small" percent={peak ? (100 * r.total) / peak : 0} showInfo={false} />
              )}
              <small>
                {fmt(r.total)} {r.delta !== null && `(${r.delta > 0 ? "+" : ""}${fmt(r.delta)})`}
                {r.context.over_budget === true && <Tag color="red">{en ? "Over" : "超预算"}</Tag>}
              </small>
            </div>
          ))}
          {rows.length > pageSize && (
            <div className="chat-tools-nav">
              <Button size="small" disabled={!start} onClick={() => select(start - 1)}>
                {en ? "Earlier" : "前一组"}
              </Button>
              <Button
                size="small"
                disabled={start + pageSize >= rows.length}
                onClick={() => select(start + pageSize)}
              >
                {en ? "Later" : "后一组"}
              </Button>
              <Button size="small" onClick={() => select(undefined)}>
                {en ? "Latest" : "最新"}
              </Button>
            </div>
          )}
          <div className="chat-tools-nav">
            <strong>
              {en ? "Messages / budget" : "消息占用 / 预算"} · {fmt(row.metric("used"))} /{" "}
              {fmt(row.metric("budget"))}
            </strong>
            <Button size="small" onClick={() => jump(row.index)}>
              {en ? "Replay" : "回放"} #{row.event.seq}
            </Button>
          </div>
          {row.context.truncated_newest === true && (
            <Tag color="orange">{en ? "Newest message truncated" : "最新消息已截断"}</Tag>
          )}
          <dl style={{display: "grid", gridTemplateColumns: "1fr auto", gap: 4}}>
            {segments.map(([key, zh, label], i) => (
              <div key={key} style={{display: "contents"}}>
                <dt>
                  {i >= parts.length && (en ? "Within system · " : "系统内 · ")}
                  {en ? label : zh}
                </dt>
                <dd>{fmt(row.metric(key))}</dd>
              </div>
            ))}
          </dl>
          <small>
            {en ? "Tool definitions are outside the message budget." : "工具定义不计入消息预算。"}
            {unit === "tokens" && (en ? " Estimates are not billed usage." : "估算值不代表计费用量。")}
          </small>
          <div>
            {en ? "Duplicate tool results" : "重复工具结果"} · {fmt(count(row.repeat.count))}{" "}
            {en ? "copies" : "份"} · {fmt(count(row.repeat.chars))} {chars}
          </div>
          {changes.length > 0 && (
            <Disclosure>
              <DisclosureSummary>
                {en ? "Compression & trimming" : "压缩与裁剪"} · {changes.length}
              </DisclosureSummary>
              {changes.slice(page * pageSize, (page + 1) * pageSize).map(({event, index}) => (
                <div key={index}>
                  <Button size="small" onClick={() => jump(index)}>
                    #{event.seq}
                  </Button>{" "}
                  {event.type === "context.compressed"
                    ? en
                      ? "Compressed"
                      : "压缩"
                    : en
                      ? "Trimmed"
                      : "裁剪"}{" "}
                  · {en ? "Saved" : "节省"} {fmt(count(event.payload.saved_chars))} {chars}
                </div>
              ))}
              {lastChange > 0 && (
                <div className="chat-tools-nav">
                  <Button size="small" disabled={!page} onClick={() => setChangePage(page - 1)}>
                    {en ? "Previous" : "上页"}
                  </Button>
                  <Button size="small" disabled={page === lastChange} onClick={() => setChangePage(page + 1)}>
                    {en ? "Next" : "下页"}
                  </Button>
                </div>
              )}
            </Disclosure>
          )}
        </>
      )}
    </Disclosure>
  );
}
