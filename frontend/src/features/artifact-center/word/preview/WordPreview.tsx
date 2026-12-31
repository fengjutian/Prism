import {Button, Dropdown, Select} from "@prism/ui";
import {createPortal} from "react-dom";
import {WordPageCanvas} from "./WordPageCanvas";
import {WordPreviewLoading} from "./WordPreviewLoading";
import "./word-dialog.css";
import {
  ChevronLeft,
  ChevronDown,
  FileText,
  BookOpen,
  GalleryVertical,
  History,
  ChevronRight,
  Download,
  PanelLeftClose,
  PanelLeftOpen,
  Minus,
  Plus,
  Maximize2,
} from "lucide-react";
import type {PDFDocumentProxy} from "pdfjs-dist";
import {useCallback, useEffect, useRef, useState} from "react";
import {
  api,
  downloadArtifact,
  downloadWordPdf,
  fetchArtifactBlob,
  request,
  renderWordDraft,
  saveResultBlob,
} from "../../../../api";
import {usePreferences} from "../../../../preferences/Preferences";
import {
  browserPaper,
  detectEngines,
  resolveRender,
  type Engine,
  type NativeEngine,
} from "../rendering/wordRendering";
import {browserPdf} from "../rendering/browserPdf";

type Changes = {
  total: number;
  changes: Array<{change: string; author?: string; date?: string; text: string}>;
};
type Props = {
  allPages?: boolean;
  filename: string;
  studio?: boolean;
  excerpt?: string;
  toolbar?: HTMLElement | null;
  onPages?: (count: number | undefined) => void;
} & (
  | {id: string; markdown?: string; draft?: never; rendered?: never}
  | {draft: File; id?: never; markdown?: never; rendered?: Blob}
);

export function WordPreview({
  id = "",
  filename,
  markdown,
  studio,
  draft,
  allPages = !studio && !draft,
  rendered,
  toolbar,
  onPages,
  excerpt,
}: Props) {
  const [snapshot, setSnapshot] = useState<Blob>();
  const [localPage, setLocalPage] = useState("");
  const {t} = usePreferences();
  const [mode, setMode] = useState<"text" | "pages" | "changes">(markdown === undefined ? "pages" : "text");
  const [text, setText] = useState(markdown);
  const [changes, setChanges] = useState<Changes>();
  const [pdf, setPdf] = useState<PDFDocumentProxy>();
  const [painted, setPainted] = useState<PDFDocumentProxy>();
  const [page, setPage] = useState(1);
  const [collapsed, setCollapsed] = useState(false);
  const navigation = useRef<HTMLElement>(null);
  useEffect(() => {
    if (collapsed || mode !== "pages") return;
    navigation.current
      ?.querySelectorAll("button")
      [page - 1]?.scrollIntoView?.({block: "nearest", inline: "nearest"});
  }, [page, collapsed, mode]);
  const [outline, setOutline] = useState<Map<number, string>>(new Map());
  useEffect(() => {
    if (!studio || !pdf) return;
    let stopped = false;
    async function loadOutline(document: PDFDocumentProxy) {
      const entries = await document.getOutline();
      const titles = new Map<number, string>();
      for (const item of (entries ?? []).slice(0, 500)) {
        if (stopped) return;
        const dest = typeof item.dest === "string" ? await document.getDestination(item.dest) : item.dest;
        if (!dest?.[0] && dest?.[0] !== 0) continue;
        const number = 1 + (typeof dest[0] === "number" ? dest[0] : await document.getPageIndex(dest[0]));
        if (!titles.has(number)) titles.set(number, item.title);
      }
      if (!stopped) setOutline(titles);
    }
    void loadOutline(pdf).catch(() => {
      /* Page navigation works without PDF bookmarks. */
    });
    return () => {
      stopped = true;
    };
  }, [pdf, studio]);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [zoom, setZoom] = useState(100);
  const [fitWidth, setFitWidth] = useState(false);
  const detail = studio && !draft;
  const [engineChoice, setEngineChoice] = useState<Engine>("server");
  const [available, setAvailable] = useState<NativeEngine[]>([]);
  const [continuous, setContinuous] = useState(Boolean(detail || allPages));
  const prioritize = continuous && pdf !== painted;
  useEffect(() => {
    if (!pdf || !prioritize) return;
    // Don't starve navigation if the initial page fails or is scrolled away.
    const timer = window.setTimeout(() => setPainted(pdf), 800);
    return () => window.clearTimeout(timer);
  }, [pdf, prioritize]);
  const [fitPage, setFitPage] = useState(false);
  const [timeout, setTimeoutError] = useState(false);
  const [stage, setStage] = useState<"fetch" | "parse" | "fallback">("fetch");
  const sheet = useRef<HTMLDivElement>(null);
  const drag = useRef<{pointer: number; y: number; top: number} | null>(null);
  const engineLabels: Record<Engine, string> = {
    word: "Microsoft Word",
    wps: "WPS Office",
    libre: t("本机 LibreOffice"),
    browser: t("浏览器本地预览"),
    server: t("Prism 服务端 LibreOffice"),
    auto: t("自动选择渲染引擎"),
  };
  useEffect(() => {
    if (detail) void detectEngines().then(setAvailable);
  }, [detail]);
  useEffect(() => {
    if (mode === "pages") onPages?.(pdf?.numPages);
  }, [pdf, onPages, mode]);
  const seek = useCallback((n: number) => {
    const root = sheet.current;
    const frame = root?.children[n - 1];
    if (root && frame)
      root.scrollTop += frame.getBoundingClientRect().top - root.getBoundingClientRect().top - 12;
  }, []);
  function go(n: number) {
    setPage(n);
    anchor.current = n;
    if (continuous) seek(n);
  }
  const anchor = useRef(1);
  // biome-ignore lint/correctness/useExhaustiveDependencies: Reposition the current page when zoom or fit changes the page offsets.
  useEffect(() => {
    if (continuous && pdf) seek(anchor.current);
  }, [continuous, pdf, seek, fitPage, fitWidth, zoom]);
  const [saving, setSaving] = useState(false);
  const [downloadFailed, setDownloadFailed] = useState(false);
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let stopped = false;
    let destroy: (() => void) | undefined;
    const controller = new AbortController();
    setSnapshot(undefined);
    setLocalPage("");
    setFailed(false);
    setStage("fetch");
    setTimeoutError(false);
    const timer = detail
      ? window.setTimeout(() => {
          stopped = true;
          controller.abort();
          destroy?.();
          destroy = undefined;
          setTimeoutError(true);
          setFailed(true);
        }, 45000)
      : undefined;
    async function renderDetail() {
      if (engineChoice === "server") return fetchArtifactBlob(id, true);
      const original = await fetchArtifactBlob(id);
      controller.signal.throwIfAborted();
      const file = new File([original], filename, {type: original.type});
      const result = await resolveRender(file, engineChoice, controller.signal, () => {});
      if (result.name === "browser") {
        const html = await browserPaper(file);
        if (!stopped) setLocalPage(html);
        return;
      }
      return result.blob;
    }
    if (attempt > 0) {
      setChanges(undefined);
      setText(markdown);
    }
    async function load() {
      if (mode === "changes") {
        const result = await request<Changes>(
          `/artifacts/${encodeURIComponent(id)}/download?preview_revisions=true`,
        );
        if (!stopped) setChanges(result);
      } else if (mode === "text") {
        if (markdown === undefined) {
          const result = await api.artifactPreview(id);
          if (!stopped) setText(result.markdown);
        }
      } else {
        const [blob, engine, worker] = await Promise.all([
          rendered ??
            (draft
              ? renderWordDraft(draft, controller.signal)
              : detail
                ? renderDetail()
                : fetchArtifactBlob(id, true)),
          import("pdfjs-dist"),
          import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
        ]);
        if (!blob || stopped) return;
        if (detail) setStage("parse");
        if (blob.type !== "application/pdf") throw new Error();
        const data = await blob.arrayBuffer();
        if (stopped) return;
        engine.GlobalWorkerOptions.workerSrc = worker.default;
        const task = engine.getDocument({data});
        destroy = () => void task.destroy();
        const document = await task.promise;
        if (!stopped) {
          setPage((n) => Math.min(n, document.numPages));
          setPdf(document);
          if (draft || detail) setSnapshot(blob);
        }
      }
    }
    void load()
      .catch(async () => {
        if (!stopped && !draft && mode === "pages" && engineChoice === "server") {
          if (detail) setStage("fallback");
          try {
            const original = await fetchArtifactBlob(id);
            if (stopped) return;
            if (original.size > 16 * 1024 * 1024) throw new Error();
            const {openDocx} = await import("../document/docxEditing");
            openDocx(new Uint8Array(await original.arrayBuffer()));
            const html = await browserPaper(original);
            if (!stopped) setLocalPage(html);
            return;
          } catch {
            // Preserve the existing error state if the local reader cannot open the source.
          }
        }
        if (!stopped) setFailed(true);
      })
      .finally(() => window.clearTimeout(timer));
    return () => {
      window.clearTimeout(timer);
      stopped = true;
      destroy?.();
      controller.abort();
      setPdf(undefined);
    };
  }, [id, mode, markdown, draft, rendered, attempt, detail, engineChoice, filename]);

  useEffect(() => {
    if (!pdf || mode !== "pages" || continuous) return;
    let stopped = false;
    let cancel: (() => void) | undefined;
    async function draw(document: PDFDocumentProxy) {
      const source = await document.getPage(page);
      const target = canvas.current;
      if (stopped || !target) return;
      const bounds = source.getViewport({scale: 1});
      const viewport = source.getViewport({scale: 1800 / Math.max(bounds.width, bounds.height)});
      target.width = Math.ceil(viewport.width);
      target.height = Math.ceil(viewport.height);
      const context = target.getContext("2d");
      if (!context) throw new Error();
      const render = source.render({canvas: target, canvasContext: context, viewport});
      cancel = () => render.cancel();
      await render.promise;
      source.cleanup();
    }
    void draw(pdf).catch(() => {
      if (!stopped) setFailed(true);
    });
    return () => {
      stopped = true;
      cancel?.();
    };
  }, [page, pdf, mode, continuous]);

  async function save(asPdf: boolean) {
    setSaving(true);
    setDownloadFailed(false);
    try {
      if (asPdf && localPage)
        await saveResultBlob(await browserPdf(localPage), filename.replace(/\.docx$/i, ".pdf"));
      else if (asPdf && detail && snapshot)
        await saveResultBlob(snapshot, filename.replace(/\.docx$/i, ".pdf"));
      else if (draft) {
        if (asPdf && snapshot) await saveResultBlob(snapshot, filename.replace(/\.docx$/i, ".pdf"));
        if (!asPdf) await saveResultBlob(draft, filename);
      } else await (asPdf ? downloadWordPdf : downloadArtifact)(id, filename);
    } catch {
      setDownloadFailed(true);
    } finally {
      setSaving(false);
    }
  }
  const paging = pdf && mode === "pages" && !failed && !localPage;
  const pager = paging && (
    <div
      className="ws-pager"
      style={{display: "flex", alignItems: "center", justifyContent: "center", gap: studio ? 8 : 16}}
    >
      <Button aria-label={t("上一页")} disabled={page <= 1} onClick={() => go(page - 1)}>
        {studio ? <ChevronLeft size={16} /> : t("上一页")}
      </Button>
      <span aria-live="polite">{t("第 {0} 页，共 {1} 页", page, pdf.numPages)}</span>
      <Button aria-label={t("下一页")} disabled={page >= pdf.numPages} onClick={() => go(page + 1)}>
        {studio ? <ChevronRight size={16} /> : t("下一页")}
      </Button>
    </div>
  );
  const showNav = studio && paging && !collapsed;
  const navLabel = collapsed ? t("展开页面导航") : t("收起页面导航");
  return (
    <section className={showNav ? "ws-preview" : undefined}>
      {showNav && (
        <aside className="ws-pages" ref={navigation}>
          <strong>{t("页面导航")}</strong>
          {Array.from({length: pdf.numPages}, (_, i) => i + 1).map((n) => (
            <Button
              key={n}
              type="text"
              aria-current={n === page ? "page" : undefined}
              title={outline.get(n)}
              aria-pressed={n === page}
              onClick={() => go(n)}
            >
              {detail && <WordPageCanvas thumbnail deferred={prioritize} pdf={pdf} index={n} />}
              <span>{t("第 {0} 页", n)}</span> <span>{outline.get(n)}</span>
            </Button>
          ))}
        </aside>
      )}
      <div className={studio ? "ws-viewer" : undefined} style={{minWidth: 0}}>
        <div
          className="ws-tools"
          style={{display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 12}}
        >
          {studio && paging && (
            <Button
              type="text"
              title={navLabel}
              aria-label={navLabel}
              aria-expanded={!collapsed}
              onClick={() => setCollapsed(!collapsed)}
            >
              {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
            </Button>
          )}
          {!draft && (
            <div className="ws-modes" style={studio ? undefined : {display: "contents"}}>
              <Button
                icon={<FileText size={14} aria-hidden="true" />}
                aria-pressed={mode === "text"}
                onClick={() => setMode("text")}
              >
                {t("文档正文")}
              </Button>
              <Button
                icon={<BookOpen size={14} aria-hidden="true" />}
                aria-pressed={mode === "pages"}
                onClick={() => setMode("pages")}
              >
                {t("分页预览")}
              </Button>
              <Button
                icon={<History size={14} aria-hidden="true" />}
                aria-pressed={mode === "changes"}
                onClick={() => setMode("changes")}
              >
                {t("修订记录")}
              </Button>
            </div>
          )}
          {studio && !detail && pager}
          {detail && mode === "pages" && (
            <div className="ws-engine-select">
              <Select
                size="small"
                aria-label={t("Word 渲染引擎")}
                value={engineChoice}
                options={[...available, "server" as const, "browser" as const].map((value) => ({
                  value,
                  label: engineLabels[value],
                }))}
                onChange={(value) => {
                  setEngineChoice(value as Engine);
                  setPage(1);
                  anchor.current = 1;
                }}
              />
            </div>
          )}
          {toolbar ? (
            createPortal(
              <Dropdown
                menu={{
                  items: [
                    {key: "word", label: t("下载 Word")},
                    {key: "pdf", label: t("下载 PDF")},
                  ],
                  onClick: ({key}) => void save(key === "pdf"),
                }}
              >
                <Button disabled={saving} icon={<Download size={15} />}>
                  {t("下载")} <ChevronDown size={14} />
                </Button>
              </Dropdown>,
              toolbar,
            )
          ) : (
            <div className="ws-downloads" style={studio ? undefined : {display: "contents"}}>
              <Button
                icon={<Download size={14} aria-hidden="true" />}
                disabled={saving}
                onClick={() => void save(false)}
              >
                {t("下载 Word")}
              </Button>
              <Button
                icon={<Download size={14} aria-hidden="true" />}
                disabled={saving || (!!draft && !snapshot)}
                onClick={() => void save(true)}
              >
                {t("下载 PDF")}
              </Button>
            </div>
          )}
        </div>
        {downloadFailed && <p role="alert">{t("下载失败，请检查权限或文件。")}</p>}
        {failed ? (
          <div role="alert">
            <p>
              {timeout
                ? t("预览超时，请重试或切换渲染引擎。")
                : t("无法预览，请检查权限、文件或 LibreOffice。")}
            </p>
            {detail && <Button onClick={() => setAttempt((n) => n + 1)}>{t("重试")}</Button>}
          </div>
        ) : mode === "text" ? (
          <pre
            style={{maxHeight: "60vh", overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}
          >
            {text ?? t("加载中…")}
          </pre>
        ) : mode === "changes" ? (
          <div style={{maxHeight: "60vh", overflow: "auto"}}>
            {!changes ? (
              t("加载中…")
            ) : changes.total === 0 ? (
              t("暂无修订记录")
            ) : (
              <>
                <p>{t("显示 {0} 条，共 {1} 条修订", changes.changes.length, changes.total)}</p>
                {changes.changes.map((item, index) => (
                  <article
                    key={index}
                    style={{borderBottom: "1px solid #8884", paddingBlock: 10, overflowWrap: "anywhere"}}
                  >
                    <strong>
                      {item.change === "ins"
                        ? t("插入文字")
                        : item.change === "del"
                          ? t("删除文字")
                          : t("其他修订")}
                    </strong>{" "}
                    {item.author} {item.date}
                    <div style={{whiteSpace: "pre-wrap"}}>
                      {item.change === "del" ? (
                        <del>{item.text}</del>
                      ) : item.change === "ins" ? (
                        <ins>{item.text}</ins>
                      ) : (
                        item.text
                      )}
                    </div>
                  </article>
                ))}
              </>
            )}
          </div>
        ) : localPage ? (
          <div>
            <p>{t("浏览器版仅供阅读，分页和浮动对象可能有差异。PDF 在本机生成，文字以图片保存。")}</p>
            <iframe
              title={t("浏览器本地预览")}
              sandbox=""
              referrerPolicy="no-referrer"
              srcDoc={localPage}
              style={{width: "100%", height: "70vh", border: 0}}
            />
          </div>
        ) : !pdf ? (
          detail ? (
            <WordPreviewLoading
              key={JSON.stringify([id, engineChoice, attempt])}
              stage={stage}
              excerpt={excerpt}
            />
          ) : (
            t("加载中…")
          )
        ) : (
          <>
            {!studio && pager}
            <div
              key={continuous ? "stream" : page}
              ref={sheet}
              data-all-pages={allPages || undefined}
              onPointerDown={(event) => {
                if (
                  !allPages ||
                  event.pointerType !== "mouse" ||
                  event.button !== 0 ||
                  !(event.target instanceof HTMLCanvasElement)
                )
                  return;
                const root = event.currentTarget;
                root.setPointerCapture(event.pointerId);
                drag.current = {pointer: event.pointerId, y: event.clientY, top: root.scrollTop};
              }}
              onPointerMove={(event) => {
                const start = drag.current;
                if (
                  start?.pointer === event.pointerId &&
                  event.currentTarget.hasPointerCapture(event.pointerId)
                )
                  event.currentTarget.scrollTop = start.top + start.y - event.clientY;
              }}
              onLostPointerCapture={() => {
                drag.current = null;
              }}
              className={fitPage ? "ws-sheet ws-fit-page" : "ws-sheet"}
              onScroll={
                continuous
                  ? (e) => {
                      const root = e.currentTarget;
                      const middle = root.getBoundingClientRect().top + root.clientHeight / 2;
                      let left = 0,
                        right = root.children.length - 1;
                      while (left < right) {
                        const mid = Math.floor((left + right) / 2);
                        if (root.children[mid].getBoundingClientRect().bottom < middle) left = mid + 1;
                        else right = mid;
                      }
                      anchor.current = left + 1;
                      setPage(left + 1);
                    }
                  : undefined
              }
              style={
                studio || allPages
                  ? undefined
                  : {maxHeight: "65vh", overflow: "auto", background: "#e8edf2", padding: 12, marginTop: 8}
              }
            >
              {continuous ? (
                Array.from({length: pdf.numPages}, (_, i) => (
                  <div
                    className="ws-stream-frame"
                    key={i}
                    style={
                      fitPage ? undefined : {width: zoom + "%", maxWidth: fitWidth ? "none" : zoom * 9.6}
                    }
                  >
                    <WordPageCanvas
                      pdf={pdf}
                      index={i + 1}
                      deferred={prioritize && i + 1 !== page}
                      onPaint={setPainted}
                    />
                  </div>
                ))
              ) : (
                <canvas
                  ref={canvas}
                  aria-label={t("第 {0} 页，共 {1} 页", page, pdf.numPages)}
                  style={{
                    width: fitPage ? "auto" : detail ? zoom + "%" : "100%",
                    maxWidth: fitPage ? "100%" : detail ? (fitWidth ? "none" : zoom * 9.6) : undefined,
                    display: "block",
                  }}
                />
              )}
            </div>
            {detail && (
              <div className="ws-page-bar">
                {pager}
                <Button
                  aria-pressed={continuous}
                  icon={
                    continuous ? (
                      <FileText size={15} aria-hidden />
                    ) : (
                      <GalleryVertical size={15} aria-hidden />
                    )
                  }
                  onClick={() => {
                    anchor.current = page;
                    setContinuous(!continuous);
                  }}
                >
                  {continuous ? t("单页阅读") : t("连续滚动")}
                </Button>
                <div className="ws-actions">
                  <Button
                    aria-label={t("缩小画布")}
                    disabled={zoom <= 50}
                    onClick={() => {
                      setFitPage(false);
                      setZoom(zoom - 10);
                    }}
                  >
                    <Minus size={15} />
                  </Button>
                  <Button
                    type="text"
                    title={t("重置缩放")}
                    onClick={() => {
                      setFitPage(false);
                      setZoom(100);
                      setFitWidth(false);
                    }}
                  >
                    {fitPage ? t("整页") : zoom + "%"}
                  </Button>
                  <Button
                    aria-label={t("放大画布")}
                    disabled={zoom >= 200}
                    onClick={() => {
                      setFitPage(false);
                      setZoom(zoom + 10);
                    }}
                  >
                    <Plus size={15} />
                  </Button>
                  <Button
                    icon={<Maximize2 size={14} />}
                    aria-pressed={fitWidth && zoom === 100}
                    onClick={() => {
                      setZoom(100);
                      setFitPage(false);
                      setFitWidth(!fitWidth || zoom !== 100);
                    }}
                  >
                    {t("适应宽度")}
                  </Button>
                  <Button
                    aria-pressed={fitPage}
                    onClick={() => {
                      setZoom(100);
                      setFitWidth(false);
                      setFitPage(!fitPage);
                    }}
                  >
                    {t("适应页面")}
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
