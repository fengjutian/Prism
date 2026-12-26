import {Button, Disclosure, DisclosureSummary, Tag} from "@prism/ui";
import {useState} from "react";
import {usePreferences} from "../../preferences/Preferences";
import type {RunEvent} from "../../types";
import {ToolSpanTree} from "./ToolSpanTree";
import {RunDiagnostics} from "./RunDiagnostics";
import {ContextInspector} from "./ContextInspector";
import {MemoryInspector} from "./MemoryInspector";
import {SkillMcpInspector} from "./SkillMcpInspector";

const pageSize = 25;
const evidence = new Set([
  "artifact.validation",
  "task.validation",
  "task.diagnosis",
  "task.reflection",
  "task.replan",
  "task.supplement",
  "task.supplement_stopped",
  "task.delivery",
  "task.root_cause",
  "task.evidence_gap",
  "task.fix_verified",
  "task.visual_verified",
  "task.project_check",
  "task.independent_review",
  "task.coverage",
]);

function metadata(value: unknown) {
  return typeof value === "string" ? value.trim().slice(0, 100) : "";
}

function describeEvent(event: RunEvent, index: number) {
  const p = event.payload;
  const code = metadata(p.error_code);
  const status = metadata(p.status);
  const failed =
    Boolean(code) ||
    status === "failed" ||
    status === "error" ||
    p.passed === false ||
    event.type.endsWith(".failed") ||
    event.type === "task.evidence_gap";
  const round = typeof p.iteration === "number" && Number.isSafeInteger(p.iteration) ? p.iteration : null;
  return {event, index, round, failed, code, status, tool: metadata(p.tool)};
}

export function RunObservability({
  events,
  truncated,
  jump,
}: {
  events: RunEvent[];
  truncated: boolean;
  jump: (index: number) => void;
}) {
  const {t, language} = usePreferences();
  const en = language === "en";
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<"all" | "errors" | "checks">("all");
  const [grouped, setGrouped] = useState(false);
  const [page, setPage] = useState(0);
  const rows = open ? events.map(describeEvent) : [];
  const errors = rows.filter((row) => row.failed);
  const checks = rows.filter((row) => evidence.has(row.event.type));
  const visible = filter === "errors" ? errors : filter === "checks" ? checks : rows;
  if (grouped) visible.sort((a, b) => (a.round ?? Infinity) - (b.round ?? Infinity));
  const last = Math.max(0, Math.ceil(visible.length / pageSize) - 1);
  const current = Math.min(page, last);
  const slice = visible.slice(current * pageSize, (current + 1) * pageSize);
  const labels = {
    all: [t("全部"), rows.length],
    errors: [t("异常"), errors.length],
    checks: [t("验收与修正"), checks.length],
  };
  return (
    <Disclosure open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <DisclosureSummary>{t("可观测中心")}</DisclosureSummary>
      {open && (
        <>
          {truncated && <small>{t("仅统计已加载的记录")}</small>}
          <ContextInspector
            events={events}
            jump={(index) => {
              jump(index);
              setOpen(false);
            }}
          />
          <MemoryInspector
            events={events}
            jump={(index) => {
              jump(index);
              setOpen(false);
            }}
          />
          <SkillMcpInspector
            events={events}
            jump={(index) => {
              jump(index);
              setOpen(false);
            }}
          />
          <RunDiagnostics
            events={events}
            jump={(index) => {
              jump(index);
              setOpen(false);
            }}
          />
          <ToolSpanTree
            events={events}
            jump={(index) => {
              jump(index);
              setOpen(false);
            }}
          />
          <div style={{display: "flex", flexWrap: "wrap", gap: 6}}>
            {(["all", "errors", "checks"] as const).map((key) => (
              <Button
                key={key}
                size="small"
                type={filter === key ? "primary" : "default"}
                aria-pressed={filter === key}
                onClick={() => {
                  setFilter(key);
                  setPage(0);
                }}
              >
                {labels[key].join(" · ")}
              </Button>
            ))}
            <Button
              size="small"
              aria-pressed={grouped}
              onClick={() => {
                setGrouped(!grouped);
                setPage(0);
              }}
            >
              {grouped ? t("切换到时间线") : t("按轮次分组")}
            </Button>
          </div>
          {!slice.length && <small>{t("没有匹配的事件")}</small>}
          {slice.map(({event, index, round, failed, code, status, tool}, i) => (
            <div key={event.id ?? index} style={{overflowWrap: "anywhere", marginBlock: 6}}>
              {grouped && slice[i - 1]?.round !== round && (
                <strong style={{display: "block"}}>
                  {round === null ? t("未标注轮次") : t("轮次 {0}", round)}
                </strong>
              )}
              <Button
                size="small"
                onClick={() => {
                  jump(index);
                  setOpen(false);
                }}
              >
                #{event.seq}
              </Button>{" "}
              <small>
                {Number.isFinite(Date.parse(event.created_at))
                  ? new Date(event.created_at).toLocaleTimeString(en ? "en-GB" : "zh-CN")
                  : "—"}
              </small>{" "}
              {[event.type, tool, status, code].filter(Boolean).join(" · ")}{" "}
              {typeof event.payload.passed === "boolean" &&
                (event.payload.passed ? t("通过") : t("未通过"))}
              {failed && <Tag color="red">{t("异常")}</Tag>}
            </div>
          ))}
          {last > 0 && (
            <div className="chat-tools-nav">
              <Button size="small" disabled={!current} onClick={() => setPage(current - 1)}>
                {t("上一页")}
              </Button>
              <small>
                {current + 1} / {last + 1}
              </small>
              <Button size="small" disabled={current === last} onClick={() => setPage(current + 1)}>
                {t("下一页")}
              </Button>
            </div>
          )}
        </>
      )}
    </Disclosure>
  );
}
