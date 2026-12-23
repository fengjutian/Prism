import {UnstyledButton} from "@prism/ui";
import {
  ChevronRight,
  Code2,
  Download,
  Eye,
  FileText,
  Folder,
  FolderOpen,
  LoaderCircle,
  RefreshCw,
  ShieldAlert,
  TriangleAlert,
  WrapText,
  X,
} from "lucide-react";
import {lazy, Suspense, useEffect, useRef, useState} from "react";
import {api, downloadWorkspaceFile} from "../../../api";
import {ApiError} from "../../../client/transport";
import {usePreferences} from "../../../preferences/Preferences";
import {fileSize, time} from "../../../shared/format";
import {Tooltip, Button} from "@prism/ui";
import {useUi} from "../../../stores/ui";
import type {WorkspaceEntry} from "../../../types";
import {buildWorkspaceHtmlPreview} from "./htmlPreview";
import {
  fileAccent,
  formatPreviewContent,
  isHtmlFile,
  languageLabel,
  looksBinary,
  workspaceFileKind,
  workspaceLanguage,
} from "./workspaceFileKind";

const WorkspaceFileEditor = lazy(() => import("./WorkspaceFileEditor"));

/** 超过这个大小就不塞进编辑器：Monaco 会卡，用户多半也只是想下载。 */
const MAX_TEXT_BYTES = 2 * 1024 * 1024;
/** 没有扩展名的文件读前 256 KB 猜一下是不是文本。 */
const MAX_SNIFF_BYTES = 256 * 1024;

type DirState = {
  status: "loading" | "ready" | "error";
  entries: WorkspaceEntry[];
  truncated: boolean;
};

type OpenFile =
  | {kind: "text"; text: string; language: string}
  | {kind: "image"; url: string}
  | {kind: "binary"}
  | {kind: "toolarge"};

const emptyDir = (status: DirState["status"]): DirState => ({status, entries: [], truncated: false});

/**
 * 智能体工作目录的资源管理器。
 *
 * 左侧是一棵按需展开的树（VS Code 的资源管理器），右侧是只读查看器：
 * 文本走 Monaco，图片直接铺开，其余格式提示下载。所有数据都来自只读接口
 * `GET /agents/{id}/workspace` 与 `/workspace/content`。
 */
export function WorkspaceBrowser({
  agentId,
  onReferencePath,
  changedPaths,
}: {
  agentId: string;
  onReferencePath?: (path: string) => void;
  changedPaths?: ReadonlySet<string>;
}) {
  const {t, language} = usePreferences();
  const [dirs, setDirs] = useState<Record<string, DirState>>({});
  const [expanded, setExpanded] = useState<string[]>([""]);
  const [selected, setSelected] = useState<WorkspaceEntry | null>(null);
  const [root, setRoot] = useState("");
  const [rootError, setRootError] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [file, setFile] = useState<OpenFile | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileFailed, setFileFailed] = useState(false);
  const [fileReloadKey, setFileReloadKey] = useState(0);
  const [wordWrap, setWordWrap] = useState(false);
  const [viewMode, setViewMode] = useState<"code" | "preview">("code");
  const [preview, setPreview] = useState<{path: string; html: string} | null>(null);
  const [previewFailed, setPreviewFailed] = useState(false);
  const [previewNonce, setPreviewNonce] = useState(0);
  const generation = useRef(0);
  const htmlFile = selected ? isHtmlFile(selected.path) : false;

  // 根目录：切换 Agent / 手动刷新时整棵树重来。
  // biome-ignore lint/correctness/useExhaustiveDependencies: reloadKey 是「刷新」信号
  useEffect(() => {
    const current = generation.current + 1;
    generation.current = current;
    setDirs({"": emptyDir("loading")});
    setExpanded([""]);
    setSelected(null);
    setRoot("");
    setRootError(null);
    void api
      .workspaceListing(agentId, "")
      .then((listing) => {
        if (generation.current !== current) return;
        setRoot(listing.root);
        setDirs({"": {status: "ready", entries: listing.entries, truncated: listing.truncated}});
      })
      .catch((error) => {
        if (generation.current !== current) return;
        setDirs({"": emptyDir("error")});
        setRootError(error instanceof ApiError ? error.status : null);
        useUi.getState().handle(error);
      });
  }, [agentId, reloadKey]);

  async function loadDir(path: string) {
    const current = generation.current;
    setDirs((prev) => ({...prev, [path]: emptyDir("loading")}));
    try {
      const listing = await api.workspaceListing(agentId, path);
      if (generation.current !== current) return;
      setDirs((prev) => ({
        ...prev,
        [path]: {status: "ready", entries: listing.entries, truncated: listing.truncated},
      }));
    } catch (error) {
      if (generation.current !== current) return;
      setDirs((prev) => ({...prev, [path]: emptyDir("error")}));
      useUi.getState().handle(error);
    }
  }

  function toggleDir(entry: WorkspaceEntry) {
    const open = expanded.includes(entry.path);
    setExpanded((prev) => (open ? prev.filter((path) => path !== entry.path) : [...prev, entry.path]));
    if (!open && (!dirs[entry.path] || dirs[entry.path].status === "error")) {
      void loadDir(entry.path);
    }
  }

  // 选中文件后按类型取内容；object URL 在卸载/切换时释放。
  // biome-ignore lint/correctness/useExhaustiveDependencies: fileReloadKey 是「重试」信号
  useEffect(() => {
    if (!selected) {
      setFile(null);
      setFileFailed(false);
      setFileLoading(false);
      return;
    }
    let active = true;
    let objectUrl: string | null = null;
    const entry = selected;
    setFile(null);
    setFileFailed(false);
    setFileLoading(true);
    void (async () => {
      try {
        const kind = workspaceFileKind(entry.path);
        if (kind === "image") {
          const blob = await api.workspaceFile(agentId, entry.path);
          if (!active) return;
          objectUrl = URL.createObjectURL(blob);
          setFile({kind: "image", url: objectUrl});
          return;
        }
        if (kind === "text") {
          if ((entry.size ?? 0) > MAX_TEXT_BYTES) {
            if (active) setFile({kind: "toolarge"});
            return;
          }
          const blob = await api.workspaceFile(agentId, entry.path);
          const bytes = new Uint8Array(await blob.arrayBuffer());
          if (!active) return;
          if (looksBinary(bytes)) {
            setFile({kind: "binary"});
            return;
          }
          setFile({
            kind: "text",
            text: new TextDecoder("utf-8").decode(bytes),
            language: workspaceLanguage(entry.path),
          });
          return;
        }
        if ((entry.size ?? 0) > MAX_SNIFF_BYTES) {
          if (active) setFile({kind: "binary"});
          return;
        }
        const blob = await api.workspaceFile(agentId, entry.path);
        const bytes = new Uint8Array(await blob.arrayBuffer());
        if (!active) return;
        setFile(
          looksBinary(bytes)
            ? {kind: "binary"}
            : {kind: "text", text: new TextDecoder("utf-8").decode(bytes), language: "plaintext"},
        );
      } catch (error) {
        if (!active) return;
        setFileFailed(true);
        useUi.getState().handle(error);
      } finally {
        if (active) setFileLoading(false);
      }
    })();
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [agentId, selected, fileReloadKey]);

  // HTML 预览：相对资源要内联成 data URL，否则 srcDoc iframe 里全是 404。
  // biome-ignore lint/correctness/useExhaustiveDependencies: previewNonce 是「刷新预览」信号
  useEffect(() => {
    if (viewMode !== "preview" || !selected || !htmlFile || file?.kind !== "text") return;
    let active = true;
    setPreview(null);
    setPreviewFailed(false);
    void buildWorkspaceHtmlPreview(agentId, selected.path, file.text)
      .then((html) => {
        if (active) setPreview({path: selected.path, html});
      })
      .catch((error) => {
        if (!active) return;
        setPreviewFailed(true);
        useUi.getState().handle(error);
      });
    return () => {
      active = false;
    };
  }, [agentId, selected, file, viewMode, previewNonce, htmlFile]);

  async function download(entry: WorkspaceEntry) {
    try {
      await downloadWorkspaceFile(agentId, entry.path, entry.name);
    } catch (error) {
      useUi.getState().handle(error);
    }
  }

  function renderDir(path: string, depth: number) {
    const state = dirs[path];
    if (!state) return null;
    if (state.status === "loading") {
      return (
        <div className="ws-tree-note">
          <LoaderCircle className="ws-spin" size={13} aria-hidden="true" /> {t("加载中…")}
        </div>
      );
    }
    if (state.status === "error") {
      return (
        <div className="ws-tree-note">
          <UnstyledButton type="button" className="ws-link" onClick={() => void loadDir(path)}>
            {t("读取失败，重试")}
          </UnstyledButton>
        </div>
      );
    }
    if (!state.entries.length) {
      return <div className="ws-tree-note">{t("这个文件夹是空的。")}</div>;
    }
    return (
      <>
        {state.entries.map((entry) => renderNode(entry, depth))}
        {state.truncated && <div className="ws-tree-note">{t("条目太多，只显示了一部分。")}</div>}
      </>
    );
  }

  function renderNode(entry: WorkspaceEntry, depth: number) {
    const isDir = entry.type === "dir";
    const open = isDir && expanded.includes(entry.path);
    const active = selected?.path === entry.path;
    const activate = () => {
      if (isDir) toggleDir(entry);
      else setSelected(entry);
    };
    return (
      <li key={entry.path} role="none">
        <UnstyledButton
          type="button"
          role="treeitem"
          aria-expanded={isDir ? open : undefined}
          aria-selected={active}
          className={`ws-row${active ? " is-selected" : ""}`}
          data-path={entry.path}
          onClick={activate}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              activate();
            } else if (event.key === "ArrowRight" && isDir && !open) {
              toggleDir(entry);
            } else if (event.key === "ArrowLeft" && isDir && open) {
              toggleDir(entry);
            }
          }}
        >
          <span className={`ws-twisty${open ? " is-open" : ""}`} aria-hidden="true">
            {isDir ? <ChevronRight size={14} /> : null}
          </span>
          {isDir ? (
            open ? (
              <FolderOpen className="ws-file-icon ws-icon-folder" size={15} aria-hidden="true" />
            ) : (
              <Folder className="ws-file-icon ws-icon-folder" size={15} aria-hidden="true" />
            )
          ) : (
            <FileText className={`ws-file-icon ${fileAccent(entry.path)}`} size={15} aria-hidden="true" />
          )}
          <span className="ws-row-label">{entry.name}</span>
          {!isDir && changedPaths?.has(entry.path) && (
            <small style={{marginInlineStart: "auto", color: "var(--accent)"}}>{t("本次变更")}</small>
          )}
        </UnstyledButton>
        {open && (
          <ul role="group" className="ws-tree-group">
            {renderDir(entry.path, depth + 1)}
          </ul>
        )}
      </li>
    );
  }

  const rootState = dirs[""];
  const segments = selected ? selected.path.split("/") : [];
  const languageId = file?.kind === "text" ? file.language : "";
  const canPreviewText = file?.kind === "text";

  function renderViewer() {
    if (!selected) {
      return (
        <div className="ws-empty">
          <span className="ws-empty-icon" aria-hidden="true">
            <FileText size={26} />
          </span>
          <h3>{t("选择左侧文件查看内容")}</h3>
          <p>
            {t(
              "点开树里的文件就能在这里查看；文本带语法高亮，HTML 可切换浏览器预览，图片直接预览，其他格式可以下载。",
            )}
          </p>
        </div>
      );
    }
    if (fileLoading) {
      return (
        <div className="ws-file-state">
          <LoaderCircle className="ws-spin" size={18} aria-hidden="true" />
          <p>{t("加载中…")}</p>
        </div>
      );
    }
    if (fileFailed) {
      return (
        <div className="ws-file-state">
          <p>{t("读取失败")}</p>
          <Button size="small" onClick={() => setFileReloadKey((value) => value + 1)}>
            {t("重试")}
          </Button>
        </div>
      );
    }
    if (!file) return null;
    if (htmlFile && viewMode === "preview") {
      if (previewFailed) {
        return (
          <div className="ws-file-state">
            <p>{t("预览失败")}</p>
            <Button size="small" onClick={() => setPreviewNonce((value) => value + 1)}>
              {t("重试")}
            </Button>
          </div>
        );
      }
      if (!preview || preview.path !== selected.path) {
        return (
          <div className="ws-file-state">
            <LoaderCircle className="ws-spin" size={18} aria-hidden="true" />
            <p>{t("正在渲染预览…")}</p>
          </div>
        );
      }
      return (
        <iframe
          className="ws-preview-frame"
          title={`${selected.name} · ${t("预览")}`}
          sandbox="allow-scripts allow-popups"
          srcDoc={preview.html}
        />
      );
    }
    if (file.kind === "image") {
      return (
        <div className="ws-image-stage">
          <img className="artifact-image-large" src={file.url} alt={selected.name} />
        </div>
      );
    }
    if (file.kind === "toolarge") {
      return (
        <div className="ws-file-state">
          <span className="ws-empty-icon" aria-hidden="true">
            <FileText size={24} />
          </span>
          <h3>{t("文件较大，暂不预览。")}</h3>
          <p>
            {fileSize(selected.size ?? 0)} · {t("下载后用本地编辑器打开。")}
          </p>
          <Button size="small" icon={<Download size={14} />} onClick={() => void download(selected)}>
            {t("下载文件")}
          </Button>
        </div>
      );
    }
    if (file.kind === "binary") {
      return (
        <div className="ws-file-state">
          <span className="ws-empty-icon" aria-hidden="true">
            <FileText size={24} />
          </span>
          <h3>{t("该文件类型不支持预览。")}</h3>
          <p>{t("下载后用对应的应用打开，或把路径交给 Agent 处理。")}</p>
          <Button size="small" icon={<Download size={14} />} onClick={() => void download(selected)}>
            {t("下载文件")}
          </Button>
        </div>
      );
    }
    return (
      <Suspense
        fallback={
          <div className="ws-file-state">
            <LoaderCircle className="ws-spin" size={18} aria-hidden="true" />
          </div>
        }
      >
        <WorkspaceFileEditor
          value={formatPreviewContent(selected.path, file.text)}
          language={file.language}
          wordWrap={wordWrap}
        />
      </Suspense>
    );
  }

  function renderRootError() {
    const denied = rootError === 403;
    const unavailable = rootError === 409;
    const title = denied ? t("尚未授权工作目录") : unavailable ? t("工作目录不可用") : t("读取工作目录失败");
    const description = denied
      ? t("当前 Agent 尚未获得本地目录授权。可在输入框重新选择工作目录，或在 Agent 配置中开启本地目录权限。")
      : unavailable
        ? t("尚未选择工作目录，或所选目录已变更。请在输入框中重新选择工作目录。")
        : t("请检查服务端连接后重试。");
    return (
      <div className="ws-tree-empty">
        <span className="ws-tree-empty-icon" aria-hidden="true">
          {denied ? <ShieldAlert size={22} /> : <TriangleAlert size={22} />}
        </span>
        <h3>{title}</h3>
        <p>{description}</p>
        <Button
          size="small"
          icon={<RefreshCw size={13} aria-hidden="true" />}
          onClick={() => setReloadKey((value) => value + 1)}
        >
          {t("重试")}
        </Button>
      </div>
    );
  }

  return (
    <div className="ws-explorer">
      <aside className="ws-sidebar">
        <header className="ws-sidebar-head">
          <Tooltip title={root || t("工作目录")}>
            <span className="ws-root-name">{root || t("工作目录")}</span>
          </Tooltip>
          <Tooltip title={t("刷新")}>
            <UnstyledButton
              type="button"
              className="ws-icon-button"
              aria-label={t("刷新")}
              onClick={() => setReloadKey((value) => value + 1)}
            >
              <RefreshCw size={14} />
            </UnstyledButton>
          </Tooltip>
        </header>
        <div className="ws-tree-scroll">
          {rootState ? (
            rootState.status === "error" ? (
              renderRootError()
            ) : (
              <ul className="ws-tree" role="tree" aria-label={t("工作目录文件")}>
                {renderDir("", 0)}
              </ul>
            )
          ) : (
            <div className="ws-tree-note">
              <LoaderCircle className="ws-spin" size={13} aria-hidden="true" /> {t("加载中…")}
            </div>
          )}
        </div>
      </aside>
      <section className="ws-main">
        <header className="ws-editor-head">
          {selected ? (
            <>
              <FileText
                className={`ws-file-icon ${fileAccent(selected.path)}`}
                size={15}
                aria-hidden="true"
              />
              <Tooltip title={selected.path}>
                <span className="ws-editor-path">
                  {segments.slice(0, -1).map((segment, index) => (
                    <span key={`${segment}-${index}`} className="ws-crumb">
                      {segment}
                      <span aria-hidden="true">/</span>
                    </span>
                  ))}
                  <span className="ws-editor-name">{selected.name}</span>
                </span>
              </Tooltip>
              <div className="ws-editor-actions">
                {onReferencePath && (
                  <Button
                    size="small"
                    title={t("将文件路径插入聊天输入框")}
                    onClick={() => onReferencePath(selected.path)}
                  >
                    {t("引用到对话")}
                  </Button>
                )}
                {htmlFile && file?.kind === "text" && (
                  <div className="ws-view-toggle" role="group" aria-label={t("查看方式")}>
                    <UnstyledButton
                      type="button"
                      className={viewMode === "code" ? "is-active" : ""}
                      aria-pressed={viewMode === "code"}
                      onClick={() => setViewMode("code")}
                    >
                      <Code2 size={13} aria-hidden="true" /> {t("代码")}
                    </UnstyledButton>
                    <UnstyledButton
                      type="button"
                      className={viewMode === "preview" ? "is-active" : ""}
                      aria-pressed={viewMode === "preview"}
                      onClick={() => setViewMode("preview")}
                    >
                      <Eye size={13} aria-hidden="true" /> {t("预览")}
                    </UnstyledButton>
                  </div>
                )}
                {htmlFile && viewMode === "preview" && (
                  <Tooltip title={t("刷新预览")}>
                    <UnstyledButton
                      type="button"
                      className="ws-icon-button"
                      aria-label={t("刷新预览")}
                      onClick={() => setPreviewNonce((value) => value + 1)}
                    >
                      <RefreshCw size={14} />
                    </UnstyledButton>
                  </Tooltip>
                )}
                {canPreviewText && viewMode === "code" && (
                  <Tooltip title={t("自动换行")}>
                    <UnstyledButton
                      type="button"
                      className={`ws-icon-button${wordWrap ? " is-on" : ""}`}
                      aria-label={t("自动换行")}
                      aria-pressed={wordWrap}
                      onClick={() => setWordWrap((value) => !value)}
                    >
                      <WrapText size={14} />
                    </UnstyledButton>
                  </Tooltip>
                )}
                <Tooltip title={t("下载")}>
                  <UnstyledButton
                    type="button"
                    className="ws-icon-button"
                    aria-label={t("下载")}
                    onClick={() => void download(selected)}
                  >
                    <Download size={14} />
                  </UnstyledButton>
                </Tooltip>
                <Tooltip title={t("关闭")}>
                  <UnstyledButton
                    type="button"
                    className="ws-icon-button"
                    aria-label={t("关闭")}
                    onClick={() => setSelected(null)}
                  >
                    <X size={14} />
                  </UnstyledButton>
                </Tooltip>
              </div>
            </>
          ) : (
            <span className="ws-editor-path">
              <span className="ws-editor-name">{t("预览")}</span>
            </span>
          )}
        </header>
        <div className="ws-editor-body">{renderViewer()}</div>
        {selected && (
          <footer className="ws-status">
            <span>
              {htmlFile && viewMode === "preview"
                ? t("浏览器预览")
                : languageId
                  ? languageLabel(languageId)
                  : t("只读")}
            </span>
            {languageId && <span>{t("只读")}</span>}
            <span className="ws-status-spacer" />
            {file?.kind === "text" && (
              <span>
                {file.text.length.toLocaleString()} {t("字符")}
              </span>
            )}
            {selected.size != null && <span>{fileSize(selected.size)}</span>}
            {selected.modified_at && <span>{time(selected.modified_at, language)}</span>}
            <span>UTF-8</span>
          </footer>
        )}
      </section>
    </div>
  );
}
