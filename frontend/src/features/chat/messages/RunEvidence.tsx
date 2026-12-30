import {Button, Collapsible, CollapsibleContent, CollapsibleTrigger, Modal} from "@prism/ui";
import {Download, Eye, File, FileCode2, FileImage, FileText, Workflow} from "lucide-react";
import {lazy, Suspense, useEffect, useRef, useState} from "react";
import {api, downloadArtifact, fetchArtifactBlob} from "../../../api";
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

const SourceEditor = lazy(() => import("../composer/WorkspaceFileEditor"));
const DeckOverview = lazy(() => import("./DeckOverview"));

export function RunNotice({message}: {message: string}) {
  const {t} = usePreferences();
  const content = <div className="chat-interruption-error">{message}</div>;
  if (message.length <= 180 && message.split("\n").length <= 4) return content;
  return (
    <Collapsible>
      <CollapsibleTrigger>{t("执行详情")}</CollapsibleTrigger>
      <CollapsibleContent>{content}</CollapsibleContent>
    </Collapsible>
  );
}

export function RunFilePreview({id, filename, close}: {id: string; filename: string; close: () => void}) {
  const {t} = usePreferences();
  const isDeck = /\.pptx$/i.test(filename);
  const [overview, setOverview] = useState(false);
  const mime =
    isDeck || /\.pdf$/i.test(filename)
      ? "application/pdf"
      : /\.png$/i.test(filename)
        ? "image/png"
        : "image/svg+xml";
  const [data, setData] = useState<{source: string; url: string}>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let closed = false;
    let url: string | undefined;
    async function load() {
      // The inline content endpoint only accepts bitmaps. Keep SVG in an image context.
      const blob = mime === "image/png" ? await api.artifactContent(id) : await fetchArtifactBlob(id, isDeck);
      if (isDeck && blob.type !== "application/pdf") throw new Error();
      if (closed) return;
      const source = mime === "image/svg+xml" ? await blob.text() : "";
      if (closed) return;
      url = URL.createObjectURL(blob.slice(0, blob.size, mime));
      setData({source, url});
    }
    void load().catch(() => {
      if (!closed) setFailed(true);
    });
    return () => {
      closed = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [id, mime, isDeck]);
  return (
    <Modal open title={filename} width="94vw" footer={null} onCancel={close}>
      {isDeck && data && (
        <Button aria-pressed={overview} onClick={() => setOverview(!overview)}>
          {overview ? t("整稿预览") : t("全页缩略图与选页重做")}
        </Button>
      )}
      {data && mime === "image/svg+xml" ? (
        <SvgPreview data={data} filename={filename} />
      ) : failed ? (
        <span role="alert">
          {isDeck ? t("PPT 预览失败，请检查下载权限、文件或 LibreOffice。") : t("预览失败")}
        </span>
      ) : !data ? (
        t("加载中…")
      ) : isDeck && overview ? (
        <Suspense fallback={t("加载中…")}>
          <DeckOverview key={id} id={id} url={data.url} close={close} />
        </Suspense>
      ) : mime === "application/pdf" ? (
        <iframe
          className="run-file-preview"
          title={filename}
          src={data.url}
          onError={() => setFailed(true)}
        />
      ) : (
        <img className="run-file-preview" alt={filename} src={data.url} onError={() => setFailed(true)} />
      )}
    </Modal>
  );
}

function SvgPreview({data, filename}: {data: {source: string; url: string}; filename: string}) {
  const {t} = usePreferences();
  const [failed, setFailed] = useState(false);
  return (
    <div className="run-svg-preview">
      <section>
        <strong>{t("源码")}</strong>
        <div>
          <Suspense fallback={t("加载中…")}>
            <SourceEditor value={data.source} language="xml" wordWrap />
          </Suspense>
        </div>
      </section>
      <section>
        <strong>{t("预览")}</strong>
        <div>
          {failed ? (
            <span role="alert">{t("预览失败")}</span>
          ) : (
            <img src={data.url} alt={filename} onError={() => setFailed(true)} />
          )}
        </div>
      </section>
    </div>
  );
}

const fileIcons = new Map([
  ["vsdx", Workflow],
  ["svg", FileCode2],
  ["png", FileImage],
  ["pdf", FileText],
]);

export function RunFiles({results}: {results: readonly ToolResultEntry[]}) {
  const {t} = usePreferences();
  const [preview, setPreview] = useState<string>();
  const [failed, setFailed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const files = new Map<string, string>();
  for (const {status, result} of results) {
    if (status !== "succeeded" || !result || typeof result !== "object") continue;
    const {artifact_id: id, filename} = result as Record<string, unknown>;
    if (typeof id === "string" && id && typeof filename === "string" && filename) files.set(id, filename);
  }
  if (!files.size) return null;
  const previous = new Set<string>();
  const latest = new Map<string, string>();
  for (const [id, filename] of files) {
    if (!/\.pptx$/i.test(filename)) continue;
    const key = filename.toLowerCase();
    const older = latest.get(key);
    if (older) previous.add(older);
    latest.set(key, id);
  }
  for (const {result, status} of results) {
    if (status !== "succeeded" || !result || typeof result !== "object") continue;
    const {artifact_id, source_artifact_id} = result as Record<string, unknown>;
    if (
      typeof source_artifact_id === "string" &&
      files.has(source_artifact_id) &&
      typeof artifact_id === "string" &&
      files.has(artifact_id)
    )
      previous.add(source_artifact_id);
  }
  return (
    <div className="run-attachments">
      {Array.from(files, ([id, filename]) => {
        if (!expanded && previous.has(id)) return null;
        const extension = filename.match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase() ?? "";
        const Icon = fileIcons.get(extension) ?? File;
        return (
          <div key={id} className="run-attachment" role="group" aria-label={filename}>
            <span className="run-attachment-icon" data-format={extension} aria-hidden="true">
              <Icon size={20} strokeWidth={1.7} />
            </span>
            <span className="run-attachment-name" title={filename}>
              {filename}
            </span>
            {["svg", "pdf", "png", "pptx"].includes(extension) && (
              <Button type="text" title={t("预览")} aria-label={t("预览")} onClick={() => setPreview(id)}>
                <Eye size={16} aria-hidden="true" />
              </Button>
            )}
            <Button
              type="text"
              title={t("下载")}
              aria-label={t("下载 {0}", filename)}
              onClick={() => {
                setFailed(false);
                void downloadArtifact(id, filename).catch(() => setFailed(true));
              }}
            >
              <Download size={16} aria-hidden="true" />
            </Button>
            {preview === id && (
              <RunFilePreview id={id} filename={filename} close={() => setPreview(undefined)} />
            )}
          </div>
        );
      })}
      {previous.size > 0 && (
        <Button size="small" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? t("收起中间版本") : t("查看中间版本（{0}）", previous.size)}
        </Button>
      )}
      {failed && <span role="alert">{t("文件下载失败，请稍后重试。")}</span>}
    </div>
  );
}
