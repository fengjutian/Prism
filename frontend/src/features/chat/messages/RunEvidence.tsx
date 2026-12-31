import {Button, Collapsible, CollapsibleContent, CollapsibleTrigger, Modal, Tag} from "@prism/ui";
import {
  Clock,
  Download,
  Eye,
  File,
  FileCode2,
  FileImage,
  FileText,
  Presentation,
  Workflow,
} from "lucide-react";
import {lazy, Suspense, useEffect, useRef, useState} from "react";
import {api, downloadArtifact, fetchArtifactBlob} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {RunEvent, ToolResultEntry} from "../../../types";

import {runDeliverables} from "./runDeliverables";
import {WordPreview} from "../../artifact-center/word/preview/WordPreview";
import {WordStudioButton} from "../../artifact-center/studio/WordStudioButton";
import {ExcelStudioButton} from "../../artifact-center/studio/ExcelStudioButton";
import {previewDocument} from "../canvas/CanvasEdit";
import {PPTPreviewLoading} from "./PPTPreviewLoading";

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
  const format = /\.(md|markdown)$/i.test(filename)
    ? "markdown"
    : /\.html?$/i.test(filename)
      ? "html"
      : undefined;
  const [raw, setRaw] = useState(false);
  const [overview, setOverview] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [ready, setReady] = useState(false);
  const mime =
    isDeck || /\.pdf$/i.test(filename)
      ? "application/pdf"
      : /\.png$/i.test(filename)
        ? "image/png"
        : "image/svg+xml";
  const [data, setData] = useState<{source: string; url: string}>();
  const [failedAttempt, setFailedAttempt] = useState<number>();
  const failed = failedAttempt === attempt;
  useEffect(() => {
    let closed = false;
    let url: string | undefined;
    setData(undefined);
    setFailedAttempt(undefined);
    setRaw(false);
    setReady(false);
    setOverview(false);
    async function load() {
      // The inline content endpoint only accepts bitmaps. Keep SVG in an image context.
      const blob = mime === "image/png" ? await api.artifactContent(id) : await fetchArtifactBlob(id, isDeck);
      if (isDeck && blob.type !== "application/pdf") throw new Error();
      if (closed) return;
      if (format) {
        const source = await blob.text();
        if (!closed) setData({source, url: previewDocument(source, format)});
        return;
      }
      const source = mime === "image/svg+xml" ? await blob.text() : "";
      if (closed) return;
      url = URL.createObjectURL(blob.slice(0, blob.size, mime));
      setData({source, url});
    }
    void load().catch(() => {
      if (!closed) setFailedAttempt(attempt);
    });
    return () => {
      closed = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [id, mime, isDeck, format, attempt]);
  return (
    <Modal open title={filename} width="94vw" footer={null} onCancel={close}>
      {isDeck && (
        <Button
          disabled={!data || failed}
          aria-pressed={overview}
          onClick={() => {
            setReady(false);
            setOverview(!overview);
          }}
        >
          {overview ? t("整稿预览") : t("全页缩略图与选页重做")}
        </Button>
      )}
      {isDeck ? (
        <div className="ppt-preview-area">
          {failed ? (
            <div className="ppt-preview-error">
              <span role="alert">{t("PPT 预览失败，请检查下载权限、文件或 LibreOffice。")}</span>
              <Button onClick={() => setAttempt((n) => n + 1)}>{t("重试")}</Button>
            </div>
          ) : overview && data ? (
            <Suspense fallback={<PPTPreviewLoading stage="overview" />}>
              <DeckOverview key={id} id={id} url={data.url} close={close} />
            </Suspense>
          ) : (
            <>
              {data && (
                <iframe
                  className="run-file-preview"
                  title={filename}
                  src={data.url}
                  onLoad={() => setReady(true)}
                  onError={() => setFailedAttempt(attempt)}
                />
              )}
              {!ready && <PPTPreviewLoading key={id} stage={data ? "open" : "fetch"} />}
            </>
          )}
        </div>
      ) : format && data ? (
        <>
          <div style={{display: "flex", gap: 8, marginBottom: 12}}>
            <Button aria-pressed={!raw} type={raw ? "default" : "primary"} onClick={() => setRaw(false)}>
              {t("预览")}
            </Button>
            <Button aria-pressed={raw} type={raw ? "primary" : "default"} onClick={() => setRaw(true)}>
              {t("源码")}
            </Button>
          </div>
          {raw ? (
            <pre
              style={{maxHeight: "70vh", overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}
            >
              {data.source}
            </pre>
          ) : (
            <iframe
              className="run-file-preview"
              title={filename}
              sandbox=""
              referrerPolicy="no-referrer"
              srcDoc={data.url}
              style={{background: "#fff"}}
            />
          )}
        </>
      ) : data && mime === "image/svg+xml" ? (
        <SvgPreview data={data} filename={filename} />
      ) : failed ? (
        <span role="alert">{t("预览失败")}</span>
      ) : !data ? (
        t("加载中…")
      ) : mime === "application/pdf" ? (
        <iframe
          className="run-file-preview"
          title={filename}
          src={data.url}
          onError={() => setFailedAttempt(attempt)}
        />
      ) : (
        <img
          className="run-file-preview"
          alt={filename}
          src={data.url}
          onError={() => setFailedAttempt(attempt)}
        />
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
  ["ppt", Presentation],
  ["pptx", Presentation],
  ["vsdx", Workflow],
  ["svg", FileCode2],
  ["png", FileImage],
  ["pdf", FileText],
]);

export function RunFiles({results}: {results: readonly ToolResultEntry[]}) {
  const {t} = usePreferences();
  const [preview, setPreview] = useState<string>();
  const [original, setOriginal] = useState(false);
  const [failed, setFailed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const files = runDeliverables(results);
  if (!files.length) return null;
  const previous = files.filter((file) => file.hidden);
  const labels = {
    final: t("正式版"),
    draft: t("草稿"),
    test: t("测试稿"),
    preview: t("预览图"),
    previous: t("历史版本"),
    file: "",
  };
  return (
    <div className="run-attachments">
      {files.map(({id, filename, role, hidden, outline, progress, order}) => {
        if (!expanded && hidden) return null;
        const extension = filename.match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase() ?? "";
        const Icon = fileIcons.get(extension) ?? File;
        const entry = results[order];
        const created =
          extension === "docx" && entry.completedAt > 0 && Number.isFinite(entry.completedAt)
            ? new Date(entry.completedAt)
            : null;
        const isRender =
          extension === "png" && (entry.tool === "word.render" || entry.tool === "word.preview");
        const source =
          isRender && entry.sourceDocumentId
            ? files.find((file) => file.id === entry.sourceDocumentId && /\.docx$/i.test(file.filename))
            : undefined;
        const document = extension === "docx" ? {id, filename} : source;
        const note = outline
          ? t("这是章节提纲，正文尚未写入。当前页数仅代表提纲。")
          : progress && progress.done < progress.total
            ? t("正文尚未写完，当前页数仅代表此版本。")
            : "";
        const status = progress ? t("已写入 {0}/{1} 章", progress.done, progress.total) : "";
        return (
          <div key={id} className="run-attachment" data-delivery={role} role="group" aria-label={filename}>
            <span className="run-attachment-icon" data-format={extension} aria-hidden="true">
              <Icon size={20} strokeWidth={1.7} />
            </span>
            {role !== "file" && (
              <Tag color={role === "final" ? "success" : role === "draft" ? "warning" : "default"}>
                {outline ? t("提纲") : labels[role]}
              </Tag>
            )}
            <span className="run-attachment-name" title={filename}>
              {filename}
            </span>
            {extension === "docx" && <WordStudioButton id={id} compact />}
            {extension === "xlsx" && <ExcelStudioButton id={id} compact />}
            {["svg", "pdf", "png", "pptx", "docx", "md", "markdown", "htm", "html"].includes(extension) && (
              <Button
                type="text"
                title={source ? t("预览完整文档") : t("预览")}
                aria-label={source ? t("预览完整文档") : t("预览")}
                onClick={() => {
                  setOriginal(false);
                  setPreview(id);
                }}
              >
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
            {(note || status || created) && (
              <small className="run-word-progress">
                {[status, note].filter(Boolean).join(" · ")}
                {created && (
                  <>
                    {(status || note) && " · "}
                    <Clock size={12} aria-hidden="true" /> {t("生成时间")}{" "}
                    <time dateTime={created.toISOString()}>{created.toLocaleString()}</time>
                  </>
                )}
              </small>
            )}
            {preview === id && document && !original ? (
              <Modal
                open
                title={document.filename}
                width={960}
                footer={null}
                onCancel={() => setPreview(undefined)}
              >
                {source && (
                  <Button size="small" icon={<FileImage size={14} />} onClick={() => setOriginal(true)}>
                    {t("查看单页原图")}
                  </Button>
                )}
                {note && <p role="status">{[status, note].filter(Boolean).join(" · ")}</p>}
                <WordPreview key={document.id} id={document.id} filename={document.filename} allPages />
              </Modal>
            ) : (
              preview === id && (
                <RunFilePreview id={id} filename={filename} close={() => setPreview(undefined)} />
              )
            )}
          </div>
        );
      })}
      {previous.length > 0 && (
        <Button size="small" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? t("收起中间版本") : t("查看中间版本（{0}）", previous.length)}
        </Button>
      )}
      {failed && <span role="alert">{t("文件下载失败，请稍后重试。")}</span>}
    </div>
  );
}
