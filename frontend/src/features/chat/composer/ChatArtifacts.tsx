import {FileText, FolderTree, Inbox, PackageOpen, RefreshCw} from "lucide-react";
import {useEffect, useState} from "react";
import {api, downloadArtifact, downloadWorkspaceFile} from "../../../api";
import {artifactFilename, isImageArtifact} from "../../../shared/artifactMedia";
import {ArtifactImage, ArtifactThumbnail} from "@shared/app/ArtifactImage";
import {usePreferences} from "../../../preferences/Preferences";
import {fileSize, time} from "../../../shared/format";
import {Button, Drawer, Modal, Inline, Spin, Tabs, Input} from "@prism/ui";
import {useUi} from "../../../stores/ui";
import type {Artifact, ArtifactPreview, WorkspaceChanges} from "../../../types";
import {WorkspaceBrowser} from "./WorkspaceBrowser";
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

export function ChatArtifacts({
  agentId,
  conversationId,
  busy,
  onReference,
}: {
  agentId: string;
  conversationId: string;
  busy: boolean;
  onReference: (artifact: Artifact) => void;
}) {
  const {t, language} = usePreferences();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<Artifact[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [preview, setPreview] = useState<ArtifactPreview | null>(null);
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
  const [latest, setLatest] = useState(false);
  const [images, setImages] = useState(false);
  const visible = artifactVersions(items, query, latest, images);

  return (
    <>
      <Button size="small" icon={<PackageOpen size={14} aria-hidden="true" />} onClick={() => setOpen(true)}>
        {t("产物")}
      </Button>
      <Drawer
        open={open}
        title={t("成果工作台")}
        width="min(1180px, 100vw)"
        className="artifact-drawer"
        styles={{body: {padding: 0, overflow: "hidden"}}}
        onClose={() => {
          setOpen(false);
          setPreview(null);
          setImagePreview(null);
        }}
      >
        <Tabs
          className="artifact-drawer-tabs"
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
              children: <WorkspaceBrowser agentId={agentId} />,
            },
            {
              key: "artifacts",
              icon: <Inbox size={15} />,
              label: `${t("产物")}${total ? ` (${total})` : ""}`,
              children: (
                <div className="artifact-pane">
                  {changes && changes.entries.length > 0 && (
                    <section className="workspace-changes">
                      <h4 className="workspace-changes-title">{t("本地文件（本次运行）")}</h4>
                      <p className="muted workspace-changes-hint">
                        {t("命令和本地写入产生的文件，这里只做展示，不能添加为输入。")}
                      </p>
                      <ul className="workspace-changes-list">
                        {changes.entries.map((entry) => {
                          const name = entry.path.split("/").pop() || entry.path;
                          return (
                            <li key={entry.path} className="workspace-change">
                              <span className="artifact-drawer-path">{entry.path}</span>
                              <small className="muted">
                                {fileSize(entry.size)} · {time(entry.modified_at, language)}
                              </small>
                              <Inline size={4}>
                                {isImageArtifact(entry.path) && (
                                  <Button size="small" onClick={() => void previewLocal(entry.path, name)}>
                                    {t("预览")}
                                  </Button>
                                )}
                                <Button
                                  variant="text"
                                  size="small"
                                  onClick={() =>
                                    void downloadWorkspaceFile(agentId, entry.path, name).catch((error) =>
                                      useUi.getState().handle(error),
                                    )
                                  }
                                >
                                  {t("下载")}
                                </Button>
                              </Inline>
                            </li>
                          );
                        })}
                      </ul>
                      {changes.truncated && <p className="muted">{t("条目太多，只显示了一部分。")}</p>}
                    </section>
                  )}
                  <div className="artifact-pane-head">
                    <p className="muted artifact-drawer-hint">
                      {t("当前对话的产物按生成时间倒序排列，同一路径按已加载记录编号。")}
                    </p>
                    <Button
                      variant="text"
                      size="small"
                      icon={<RefreshCw size={14} />}
                      onClick={() => setRetry((value) => value + 1)}
                    >
                      {t("刷新")}
                    </Button>
                  </div>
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
                      <Inline wrap>
                        <Input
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
                      </Inline>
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
                                <Inline wrap>
                                  {image && (
                                    <Button variant="text" size="small" onClick={() => setImagePreview(item)}>
                                      {t("预览")}
                                    </Button>
                                  )}
                                  {filename.toLowerCase().endsWith(".docx") && (
                                    <Button
                                      size="small"
                                      disabled={previewing}
                                      onClick={() => void openPreview(item)}
                                    >
                                      {t("预览")}
                                    </Button>
                                  )}
                                  <Button
                                    variant="text"
                                    size="small"
                                    onClick={() =>
                                      void downloadArtifact(item.id, filename).catch((error) =>
                                        useUi.getState().handle(error),
                                      )
                                    }
                                  >
                                    {t("下载")}
                                  </Button>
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
                              </div>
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
      <Modal
        open={open && preview !== null}
        title={preview?.filename}
        footer={null}
        width={860}
        onCancel={() => setPreview(null)}
      >
        <pre style={{maxHeight: "60vh", overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}>
          {preview?.markdown}
        </pre>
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
