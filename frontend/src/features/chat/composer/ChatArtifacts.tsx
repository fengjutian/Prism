import {RunFilePreview} from "../messages/RunEvidence";
import {WordPreview} from "../../artifact-center/word/preview/WordPreview";
import {
  ChevronDown,
  ChevronUp,
  FileCode2,
  FileImage,
  FileText,
  FolderOpen,
  FolderTree,
  Inbox,
  PackageOpen,
  RefreshCw,
} from "lucide-react";
import {useEffect, useRef, useState} from "react";
import {api, downloadArtifact, downloadWorkspaceFile} from "../../../api";
import {WordStudioButton} from "../../artifact-center/studio/WordStudioButton";
import {MindMapButton} from "../../artifact-center/studio/MindMapButton";
import {ExcelStudioButton} from "../../artifact-center/studio/ExcelStudioButton";
import {isTauri} from "../../../desktop/runtime";
import {artifactFilename, isImageArtifact} from "@shared/media/artifactMedia";
import {ArtifactImage, ArtifactThumbnail} from "@shared/media/ArtifactImage";
import {usePreferences} from "../../../preferences/Preferences";
import {fileSize, time} from "../../../shared/format";
import {Button, Drawer, Modal, Inline, Spin, Tabs, Input} from "@prism/ui";
import {useChat} from "../../../stores/chat";
import {useUi} from "../../../stores/ui";
import type {Artifact, ArtifactPreview, WorkspaceChanges} from "../../../types";
import {WorkspaceBrowser} from "./WorkspaceBrowser";
import "./artifactPane.css";
import {CompareScreenshots} from "./CompareScreenshots";

/** 服务端单页上限是 200；这里按页拉完，保证「全部产物」真的全都在列表里。 */
const pageSize = 200;
/** 兜底：真到了这个量级，一次性铺开只会把界面拖死。 */
const maxItems = 1000;

export function artifactVersions(items: Artifact[], query: string, latest: boolean, images: boolean) {
  const counts = new Map<string, number>();
  const versions = [...items]
    .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
    .map((item) => {
      const version = (counts.get(item.path) ?? 0) + 1;
      counts.set(item.path, version);
      return {item, version};
    });
  const needle = query.trim().toLowerCase();
  return versions
    .reverse()
    .map((row) => ({...row, count: counts.get(row.item.path) ?? 1}))
    .filter(
      ({item, version, count}) =>
        (!latest || version === count) &&
        (!images || isImageArtifact(item.path)) &&
        [item.path, item.run_id, item.tool_name].some((value) => value?.toLowerCase().includes(needle)),
    );
}

function ResultDownload({save}: {save: () => Promise<string | null | undefined>}) {
  const {t} = usePreferences();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  async function download() {
    setBusy(true);
    setFailed(false);
    setSaved(null);
    try {
      setSaved((await save()) ?? null);
    } catch (error) {
      setFailed(true);
      useUi.getState().handle(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button variant="text" size="small" loading={busy} disabled={busy} onClick={() => void download()}>
        {busy ? t("处理中…") : t("下载")}
      </Button>
      {saved && (
        <small role="status" title={saved}>
          {t("已保存")}
        </small>
      )}
      {failed && <small role="alert">{t("文件下载失败，请稍后重试。")}</small>}
    </>
  );
}

export function ChatArtifacts({
  agentId,
  conversationId,
  busy,
  onReference,
  open: controlledOpen,
  onOpenChange,
}: {
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  agentId: string;
  conversationId: string;
  busy: boolean;
  onReference: (artifact: Artifact) => void;
}) {
  const {t, language} = usePreferences();
  const [showAllFiles, setShowAllFiles] = useState(false);
  const [localOpen, setLocalOpen] = useState(false);
  const open = controlledOpen ?? localOpen;
  const setOpen = onOpenChange ?? setLocalOpen;
  const [items, setItems] = useState<Artifact[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [preview, setPreview] = useState<ArtifactPreview | null>(null);
  const [deck, setDeck] = useState<Artifact | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [imagePreview, setImagePreview] = useState<Artifact | null>(null);
  const [changes, setChanges] = useState<WorkspaceChanges | null>(null);
  const [localPreview, setLocalPreview] = useState<{name: string; url: string} | null>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: retry/busy 是重新拉取列表的信号
  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    setFailed(false);
    void (async () => {
      const collected: Artifact[] = [];
      let reported = 0;
      for (let offset = 0; offset < maxItems; offset += pageSize) {
        const result = await api.artifacts({conversation_id: conversationId, limit: pageSize, offset});
        if (!active) return;
        reported = result.total;
        collected.push(...result.items);
        if (result.items.length < pageSize || collected.length >= result.total) break;
      }
      if (!active) return;
      setItems(collected);
      setTotal(reported);
      setLoading(false);
    })().catch((error) => {
      if (!active) return;
      setFailed(true);
      setLoading(false);
      useUi.getState().handle(error);
    });
    return () => {
      active = false;
    };
  }, [conversationId, open, retry, busy]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: retry/busy 是重新拉取的信号
  useEffect(() => {
    if (!open) return;
    let active = true;
    setChanges(null);
    void api
      .workspaceChanges(agentId, conversationId)
      .then((value) => {
        if (active) setChanges(value);
      })
      .catch(() => {
        // 本地文件只是附加信息：接口失败不该让整个产物抽屉报错。
        if (active) setChanges({entries: [], truncated: false});
      });
    return () => {
      active = false;
    };
  }, [agentId, conversationId, open, retry, busy]);

  function folderButton(target: {path: string} | {artifactId: string}) {
    if (!isTauri()) return null;
    async function reveal() {
      try {
        const local = "path" in target;
        const path = local ? target.path : await api.artifactLocation(target.artifactId);
        if (!path) throw new Error();
        const {invoke} = await import("@tauri-apps/api/core");
        await invoke("reveal_result_file", {agentId: local ? agentId : null, path});
      } catch {
        useUi.getState().setNotice(t("无法打开目录，请检查目录是否仍然存在。"));
      }
    }
    return (
      <Button
        variant="text"
        size="small"
        title={t("打开所在文件夹")}
        aria-label={t("打开所在文件夹")}
        onClick={() => void reveal()}
      >
        <FolderOpen size={16} />
      </Button>
    );
  }

  async function previewLocal(path: string, name: string) {
    try {
      const blob = await api.workspaceFile(agentId, path);
      setLocalPreview({name, url: URL.createObjectURL(blob)});
    } catch (error) {
      useUi.getState().handle(error);
    }
  }

  function closeLocalPreview() {
    if (localPreview) URL.revokeObjectURL(localPreview.url);
    setLocalPreview(null);
  }

  async function openPreview(item: Artifact) {
    if (/\.(pptx|md|markdown|html?)$/i.test(item.path)) return setDeck(item);
    setPreviewing(true);
    try {
      setPreview(await api.artifactPreview(item.id));
    } catch (error) {
      useUi.getState().handle(error);
    } finally {
      setPreviewing(false);
    }
  }

  const truncated = items.length < total;
  const [query, setQuery] = useState("");
  const [latest, setLatest] = useState(true);
  const [images, setImages] = useState(false);
  const focusDraft = useRef(false);
  function referencePath(path: string) {
    const chat = useChat.getState();
    focusDraft.current = true;
    useUi.getState().setNotice(t("已插入聊天输入框 @{0}", path));
    chat.setInput((chat.input ? chat.input + "\n" : "") + "@" + path + " ");
    setOpen(false);
  }

  const visible = artifactVersions(items, query, latest, images);

  return (
    <>
      <Button size="small" icon={<PackageOpen size={14} aria-hidden="true" />} onClick={() => setOpen(true)}>
        {t("成果工作台")}
      </Button>
      <Drawer
        open={open}
        title={t("成果工作台")}
        width="min(1180px, 100vw)"
        className="artifact-drawer"
        finalFocus={() => {
          if (!focusDraft.current) return true;
          focusDraft.current = false;
          const editor = document.querySelector<HTMLElement>(
            '.chat-workspace .composer [contenteditable="true"]',
          );
          if (!editor) return true;
          editor.focus();
          const selection = window.getSelection();
          selection?.selectAllChildren(editor);
          selection?.collapseToEnd();
          editor.scrollTop = editor.scrollHeight;
          return editor;
        }}
        styles={{body: {padding: 0, overflow: "hidden"}}}
        onClose={() => {
          setOpen(false);
          setDeck(null);
          setPreview(null);
          setImagePreview(null);
        }}
      >
        <Tabs
          className="artifact-drawer-tabs"
          lazy
          size="small"
          defaultActiveKey="artifacts"
          items={[
            {
              key: "compare",
              label: t("并排验收"),
              children: <CompareScreenshots agentId={agentId} conversationId={conversationId} />,
            },
            {
              key: "files",
              icon: <FolderTree size={15} />,
              label: t("文件"),
              children: (
                <WorkspaceBrowser
                  agentId={agentId}
                  onReferencePath={referencePath}
                  changedPaths={new Set(changes?.entries.map((entry) => entry.path))}
                />
              ),
            },
            {
              key: "artifacts",
              icon: <Inbox size={15} />,
              label: `${t("产物")}${total ? ` (${total})` : ""}`,
              children: (
                <div className="artifact-pane delivery-pane">
                  {changes && changes.entries.length > 0 && (
                    <section className="run-files">
                      <header className="delivery-heading">
                        <FolderTree size={17} />
                        <h4>{t("本地文件（本次运行）")}</h4>
                        <span>
                          {changes.entries.length}
                          {changes.truncated && "+"}
                        </span>
                      </header>
                      <p className="delivery-caption">
                        {t("按修改时间排序。点击「引用到对话」将文件路径插入聊天输入框。")}
                      </p>
                      <ul className="run-files-list">
                        {changes.entries.slice(0, showAllFiles ? undefined : 5).map((entry) => {
                          const name = entry.path.split("/").pop() || entry.path;
                          const folder = entry.path.slice(0, -name.length);
                          const Icon = isImageArtifact(entry.path)
                            ? FileImage
                            : /\.(js|ts|py|html|css|json)$/i.test(name)
                              ? FileCode2
                              : FileText;
                          return (
                            <li key={entry.path} className="run-file">
                              <div className="run-file-info" title={entry.path}>
                                <span className="run-file-icon">
                                  <Icon size={17} />
                                </span>
                                <div>
                                  <strong>{name}</strong>
                                  {folder && (
                                    <small dir="rtl">
                                      <bdi dir="ltr">{folder}</bdi>
                                    </small>
                                  )}
                                </div>
                              </div>
                              <small className="muted">
                                {fileSize(entry.size)} · {time(entry.modified_at, language)}
                              </small>
                              <Inline size={4} className="run-file-actions">
                                {folderButton({path: entry.path})}
                                <Button
                                  title={t("将文件路径插入聊天输入框")}
                                  variant="text"
                                  size="small"
                                  onClick={() => referencePath(entry.path)}
                                >
                                  {t("引用到对话")}
                                </Button>
                                {isImageArtifact(entry.path) && (
                                  <Button size="small" onClick={() => void previewLocal(entry.path, name)}>
                                    {t("预览")}
                                  </Button>
                                )}
                                <ResultDownload
                                  save={() => downloadWorkspaceFile(agentId, entry.path, name)}
                                />
                              </Inline>
                            </li>
                          );
                        })}
                      </ul>
                      {changes.entries.length > 5 && (
                        <div className="run-files-more">
                          <Button
                            size="small"
                            variant="text"
                            aria-expanded={showAllFiles}
                            icon={showAllFiles ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                            onClick={() => setShowAllFiles(!showAllFiles)}
                          >
                            {showAllFiles
                              ? t("收起文件")
                              : t("展开其余 {0} 个文件", String(changes.entries.length - 5))}
                          </Button>
                        </div>
                      )}
                      {changes.truncated && <p className="muted">{t("条目太多，只显示了一部分。")}</p>}
                    </section>
                  )}
                  <header className="delivery-heading">
                    <Inbox size={17} />
                    <h4>{t("会话产物")}</h4>
                    <span>{total}</span>
                    <Button
                      variant="text"
                      size="small"
                      icon={<RefreshCw size={14} />}
                      onClick={() => setRetry((value) => value + 1)}
                    >
                      {t("刷新")}
                    </Button>
                  </header>
                  {failed ? (
                    <div className="artifact-pane-state">
                      <p className="muted">{t("产物列表加载失败。")}</p>
                      <Button size="small" onClick={() => setRetry((value) => value + 1)}>
                        {t("重试")}
                      </Button>
                    </div>
                  ) : loading ? (
                    <div className="artifact-pane-state">
                      <Spin />
                    </div>
                  ) : !items.length ? (
                    <div className="artifact-pane-state">
                      <Inbox size={22} aria-hidden="true" />
                      <p>{t("还没有产物。")}</p>
                    </div>
                  ) : (
                    <>
                      <div className="delivery-filters">
                        <Input
                          aria-label={t("搜索路径、工具或运行 ID")}
                          placeholder={t("搜索路径、工具或运行 ID")}
                          value={query}
                          onChange={(event) => setQuery(event.target.value)}
                        />
                        <Button size="small" aria-pressed={latest} onClick={() => setLatest(!latest)}>
                          {latest ? t("显示所有版本") : t("仅最新版本")}
                        </Button>
                        <Button size="small" aria-pressed={images} onClick={() => setImages(!images)}>
                          {images ? t("全部类型") : t("仅图片")}
                        </Button>
                        <small>
                          {visible.length} / {total}
                        </small>
                      </div>
                      {!visible.length && <p>{t("没有匹配的产物。")}</p>}
                      <ul className="artifact-drawer-list">
                        {visible.map(({item, version, count}) => {
                          const filename = artifactFilename(item.path);
                          const image = isImageArtifact(item.path);
                          return (
                            <li key={item.id} className="artifact-drawer-item">
                              {image ? (
                                <ArtifactThumbnail artifact={item} onOpen={() => setImagePreview(item)} />
                              ) : (
                                <span className="artifact-file-badge" aria-hidden="true">
                                  <FileText size={20} />
                                </span>
                              )}
                              <div className="artifact-drawer-meta">
                                <span className="artifact-drawer-path">{item.path}</span>
                                <small className="muted">
                                  {count > 1 && `v${version}/${count} · `}
                                  {item.tool_name} · {item.run_id?.slice(0, 8)} · {fileSize(item.size_bytes)}{" "}
                                  · {time(item.created_at, language)}
                                </small>
                              </div>
                              <Inline wrap className="delivery-actions" size={4}>
                                {image && (
                                  <Button variant="text" size="small" onClick={() => setImagePreview(item)}>
                                    {t("预览")}
                                  </Button>
                                )}
                                {/\.(docx|pptx|md|markdown|html?)$/i.test(filename) && (
                                  <Button
                                    size="small"
                                    disabled={previewing}
                                    onClick={() => void openPreview(item)}
                                  >
                                    {t("预览")}
                                  </Button>
                                )}
                                {/\.docx$/i.test(filename) && <WordStudioButton id={item.id} />}
                                {/\.mindmap\.json$/i.test(filename) && <MindMapButton id={item.id} />}
                                {/\.xlsx$/i.test(filename) && <ExcelStudioButton id={item.id} />}
                                {folderButton({artifactId: item.id})}
                                <ResultDownload save={() => downloadArtifact(item.id, filename)} />
                                <Button
                                  size="small"
                                  disabled={busy}
                                  onClick={() => {
                                    onReference(item);
                                    setOpen(false);
                                  }}
                                >
                                  {t("添加为输入")}
                                </Button>
                              </Inline>
                            </li>
                          );
                        })}
                      </ul>
                      {truncated && (
                        <p className="muted">
                          {t("产物较多，仅显示前")} {items.length}/{total}
                        </p>
                      )}
                    </>
                  )}
                </div>
              ),
            },
          ]}
        />
      </Drawer>
      {open && deck && (
        <RunFilePreview id={deck.id} filename={artifactFilename(deck.path)} close={() => setDeck(null)} />
      )}
      <Modal
        open={open && preview !== null}
        title={preview?.filename}
        footer={null}
        width={860}
        onCancel={() => setPreview(null)}
      >
        {open && preview && <WordPreview key={preview.artifact_id} id={preview.artifact_id} {...preview} />}
      </Modal>
      <Modal
        open={open && imagePreview !== null}
        title={imagePreview ? artifactFilename(imagePreview.path) : ""}
        footer={null}
        width={980}
        onCancel={() => setImagePreview(null)}
      >
        {imagePreview && <ArtifactImage artifact={imagePreview} />}
      </Modal>
      <Modal
        open={localPreview !== null}
        title={localPreview?.name}
        footer={null}
        width={960}
        onCancel={closeLocalPreview}
      >
        {localPreview && (
          <img className="artifact-image-large" src={localPreview.url} alt={localPreview.name} />
        )}
      </Modal>
    </>
  );
}
