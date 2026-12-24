import {Button, Disclosure, DisclosureSummary, Tag} from "@prism/ui";
import {useState} from "react";
import type {RunEvent} from "../../types";

type Endpoint = {event: RunEvent; index: number};
const pageSize = 25;

export function collectToolSpans(events: RunEvent[]) {
  const groups = new Map<string, Endpoint[]>();
  const run = events[0]?.run_id;
  let unlinked = 0;
  events.forEach((event, index) => {
    if (
      !["model.request", "model.response", "tool.started", "tool.result", "tool.interrupted"].includes(
        event.type,
      )
    )
      return;
    const p = event.payload;
    const id = p.span_id;
    if (
      !run ||
      event.run_id !== run ||
      p.trace_id !== run ||
      p.parent_span_id !== run ||
      typeof id !== "string" ||
      !id.trim() ||
      id === run
    ) {
      unlinked++;
      return;
    }
    const group = groups.get(id) ?? [];
    group.push({event, index});
    groups.set(id, group);
  });
  const spans = Array.from(groups, ([id, points]) => {
    const [first, last] = points;
    const model = first.event.type.startsWith("model.");
    const complete =
      points.length === 2 &&
      first.event.seq < last.event.seq &&
      (model
        ? first.event.type === "model.request" && last.event.type === "model.response"
        : first.event.type === "tool.started" &&
          ["tool.result", "tool.interrupted"].includes(last.event.type) &&
          first.event.payload.tool === last.event.payload.tool);
    const end = complete ? last.event.payload : undefined;
    const ms = end?.duration_ms;
    const links = end?.child_runs;
    const children =
      Array.isArray(links) && ["spawn_subagent", "spawn_subagents"].includes(String(first.event.payload.tool))
        ? links.filter(
            (link): link is {run_id: string; role: "initial" | "retry" | "review"; index: number} =>
              typeof link?.run_id === "string" &&
              link.run_id.length > 0 &&
              link.run_id !== run &&
              ["initial", "retry", "review"].includes(link.role) &&
              Number.isSafeInteger(link.index) &&
              link.index >= 0,
          )
        : [];
    return {
      id,
      model,
      children,
      points,
      complete,
      tool: model ? end?.model : first.event.payload.tool,
      status: model ? "model.response" : end?.status,
      duration: typeof ms === "number" && Number.isFinite(ms) && ms >= 0 ? ms : null,
    };
  });
  return {spans, unlinked};
}

export function ToolSpanTree({
  events,
  en,
  jump,
}: {
  events: RunEvent[];
  en: boolean;
  jump: (i: number) => void;
}) {
  const [page, setPage] = useState(0);
  const {spans, unlinked} = collectToolSpans(events);
  const last = Math.max(0, Math.ceil(spans.length / pageSize) - 1);
  const current = Math.min(last, page);
  if (!spans.length && !unlinked) return null;
  return (
    <Disclosure>
      <DisclosureSummary>
        {en ? "Model & tool call tree" : "模型与工具调用树"} · {spans.length}
      </DisclosureSummary>
      {unlinked > 0 && (
        <small>
          {en ? "Unlinked events in timeline" : "时间线中未关联的事件"} · {unlinked}
        </small>
      )}
      {spans.length > 0 && (
        <div>
          <strong>
            {en ? "Run" : "运行"} · {events[0].run_id.slice(0, 8)}
          </strong>
        </div>
      )}
      {spans
        .slice(current * pageSize, (current + 1) * pageSize)
        .map(({id, points, complete, tool, status, duration, model, children}) => (
          <div
            key={id}
            style={{
              borderInlineStart: "2px solid currentColor",
              paddingInlineStart: 10,
              marginBlock: 8,
              overflowWrap: "anywhere",
            }}
          >
            {model && <Tag>{en ? "Model" : "模型"}</Tag>}
            <strong>{typeof tool === "string" ? tool : "—"}</strong>{" "}
            {complete ? (
              <Tag>{typeof status === "string" ? status : "—"}</Tag>
            ) : (
              <Tag color="orange">{en ? "Incomplete" : "记录不完整"}</Tag>
            )}{" "}
            {duration === null ? "—" : `${duration} ms`}
            <div style={{display: "flex", gap: 6, flexWrap: "wrap"}}>
              {points.map(({event, index}) => (
                <Button key={index} size="small" onClick={() => jump(index)}>
                  {event.type === "tool.started" || event.type === "model.request"
                    ? en
                      ? "Start"
                      : "开始"
                    : event.type === "tool.interrupted"
                      ? en
                        ? "Interrupted"
                        : "中断"
                      : en
                        ? "Result"
                        : "结果"}{" "}
                  #{event.seq}
                </Button>
              ))}
            </div>
            {children.map((child) => (
              <div key={child.run_id} style={{marginInlineStart: 12, marginBlock: 6}}>
                ↳ {en ? "Subagent" : "子任务"} {child.index + 1} ·{" "}
                {en ? child.role : {initial: "首次执行", retry: "重试", review: "复核"}[child.role]}
                <div>
                  <code>{child.run_id}</code>
                </div>
              </div>
            ))}
          </div>
        ))}
      {last > 0 && (
        <div className="chat-tools-nav">
          <Button size="small" disabled={!current} onClick={() => setPage(current - 1)}>
            {en ? "Previous" : "上页"}
          </Button>
          {current + 1} / {last + 1}
          <Button size="small" disabled={current === last} onClick={() => setPage(current + 1)}>
            {en ? "Next" : "下页"}
          </Button>
        </div>
      )}
    </Disclosure>
  );
}
