import {Button, Collapsible, CollapsibleContent, CollapsibleTrigger} from "@prism/ui";
import {useEffect, useRef, useState} from "react";
import {api, downloadArtifact} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {RunEvent, ToolResultEntry} from "../../../types";

type Timing = {model?: number; tools: number; retries: string[]};

export function collectTimings(events: RunEvent[], previous = new Map<number, Timing>()) {
  const rows = new Map(previous);
  for (const {type, payload} of events) {
    const {iteration, duration_ms: duration, reason} = payload;
    if (typeof iteration !== "number" || iteration < 1) continue;
    const row = {...(rows.get(iteration) ?? {tools: 0, retries: []})};
    if (type === "model.response" && typeof duration === "number") row.model = duration;
    else if (type === "tool.result" && typeof duration === "number") row.tools += duration;
    else if (type === "model.retry_wait" || type === "model.retry" || type === "model.rate_limit") {
      const kind = type === "model.rate_limit" ? "rate_limit" : String(reason);
      if (!row.retries.includes(kind)) row.retries = [...row.retries, kind];
    } else continue;
    rows.set(iteration, row);
  }
  return rows;
}

export function TurnMetrics({runId, turn}: {runId: string; turn: number}) {
  const {t} = usePreferences();
  const [rows, setRows] = useState(new Map<number, Timing>());
  const offset = useRef(0);
  useEffect(() => {
    if (!turn) return;
    let cancelled = false;
    async function read() {
      while (!cancelled) {
        const page = await api.runEvents(runId, {offset: offset.current, limit: 200});
        if (cancelled || !page.items.length) return;
        offset.current += page.items.length;
        setRows((current) => collectTimings(page.items, current));
        if (offset.current >= page.total) return;
      }
    }
    // Telemetry is optional; leave the live stream intact if the run log is unavailable.
    void read().catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [runId, turn]);
  if (!rows.size) return null;
  const retry = (kind: string) => {
    if (kind === "timeout") return t("模型响应超时");
    if (kind === "rate_limit") return t("模型请求受限");
    if (kind === "busy") return t("模型服务繁忙");
    return kind === "connection" ? t("模型连接中断") : t("模型请求异常");
  };
  const entries = [...rows].reverse();
  const line = ([index, row]: [number, Timing]) => (
    <div key={index}>
      {t(
        "第 {0} 轮 · 模型 {1} · 工具 {2}",
        index,
        row.model == null ? "—" : t("{0} 秒", (row.model / 1000).toFixed(2)),
        t("{0} 秒", (row.tools / 1000).toFixed(2)),
      )}
      {row.retries.length > 0 && <span> · {t("重试原因 {0}", row.retries.map(retry).join(" / "))}</span>}
    </div>
  );
  return (
    <Collapsible className="turn-metrics">
      <CollapsibleTrigger>{line(entries[0])}</CollapsibleTrigger>
      <CollapsibleContent>{entries.slice(1).map(line)}</CollapsibleContent>
    </Collapsible>
  );
}

export function RunFiles({results}: {results: readonly ToolResultEntry[]}) {
  const {t} = usePreferences();
  const [failed, setFailed] = useState(false);
  const files = new Map<string, string>();
  for (const {status, result} of results) {
    if (status !== "succeeded" || !result || typeof result !== "object") continue;
    const {artifact_id: id, filename} = result as Record<string, unknown>;
    if (typeof id === "string" && id && typeof filename === "string" && filename) files.set(id, filename);
  }
  if (!files.size) return null;
  return (
    <div className="run-files">
      {Array.from(files, ([id, filename]) => (
        <Button
          key={id}
          size="small"
          onClick={() => {
            setFailed(false);
            void downloadArtifact(id, filename).catch(() => setFailed(true));
          }}
        >
          {t("下载 {0}", filename)}
        </Button>
      ))}
      {failed && <span role="alert">{t("文件下载失败，请稍后重试。")}</span>}
    </div>
  );
}
