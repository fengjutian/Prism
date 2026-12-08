import {useEffect, useState} from "react";
import {api, downloadArtifact, downloadWorkspaceFile} from "../../../api";
import {artifactFilename, isImageArtifact} from "../../../shared/artifactMedia";
import {ArtifactImage, ArtifactThumbnail} from "../../../shared/ui/ArtifactImage";
import {usePreferences} from "../../../preferences/Preferences";
import {fileSize, time} from "../../../shared/format";
import {Button, Drawer, Modal, Space, Spin, Tabs} from "../../../shared/ui/kit";
import {useUi} from "../../../stores/ui";
import type {Artifact, ArtifactPreview, WorkspaceChanges} from "../../../types";
import {WorkspaceBrowser} from "./WorkspaceBrowser";

/** 服务端单页上限是 200；这里按页拉完，保证「全部产物」真的全都在列表里。 */
const pageSize = 200;
/** 兜底：真到了这个量级，一次性铺开只会把界面拖死。 */
const maxItems = 1000;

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
        const result = await api.artifacts({agent_id: agentId, limit: pageSize, offset});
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
  }, [agentId, open, retry, busy]);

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

  return (
    <>
      <Button size="small" onClick={() => setOpen(true)}>
        {t("产物")}
      </Button>
      <Drawer
        open={open}
        title={t("产物")}
        width="min(760px, 100vw)"
        onClose={() => {
          setOpen(false);
          setPreview(null);
          setImagePreview(null);
        }}
      >
        <Tabs
          defaultActiveKey="files"
          items={[
            {key: "files", label: t("文件"), children: <WorkspaceBrowser agentId={agentId} />},
            {
              key: "artifacts",
              label: `${t("产物")}${total ? ` (${total})` : ""}`,
              children: (
                <>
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
                              <Space size={4}>
                                {isImageArtifact(entry.path) && (
                                  <Button
                                    size="small"
                                    onClick={() => void previewLocal(entry.path, name)}
                                  >
                                    {t("预览")}
                                  </Button>
                                )}
                                <Button
                                  size="small"
                                  onClick={() =>
                                    void downloadWorkspaceFile(agentId, entry.path, name).catch(
                                      (error) => useUi.getState().handle(error),
                                    )
                                  }
                                >
                                  {t("下载")}
                                </Button>
                              </Space>
                            </li>
                          );
                        })}
                      </ul>
                      {changes.truncated && (
                        <p className="muted">{t("条目太多，只显示了一部分。")}</p>
                      )}
                    </section>
                  )}
                  <p className="muted artifact-drawer-hint">
                    {t("这里是该智能体的全部产物，跨会话按生成时间倒序。图片点缩略图即可预览。")}
                  </p>
                  {failed ? (
                    <Button onClick={() => setRetry((value) => value + 1)}>{t("重试")}</Button>
                  ) : loading ? (
                    <Spin />
                  ) : !items.length ? (
                    <p>{t("还没有产物。")}</p>
                  ) : (
                    <>
                      <ul className="artifact-drawer-list">
                        {items.map((item) => {
                          const filename = artifactFilename(item.path);
                          const image = isImageArtifact(item.path);
                          return (
                            <li key={item.id} className="artifact-drawer-item">
                              {image && (
                                <ArtifactThumbnail
                                  artifact={item}
                                  onOpen={() => setImagePreview(item)}
                                />
                              )}
                              <div className="artifact-drawer-meta">
                                <span className="artifact-drawer-path">{item.path}</span>
                                <small className="muted">
                                  {item.tool_name} · {fileSize(item.size_bytes)} ·{" "}
                                  {time(item.created_at, language)}
                                </small>
                                <Space wrap>
                                  {image && (
                                    <Button size="small" onClick={() => setImagePreview(item)}>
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
                                </Space>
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
                </>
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
        <pre
          style={{maxHeight: "60vh", overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}
        >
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
