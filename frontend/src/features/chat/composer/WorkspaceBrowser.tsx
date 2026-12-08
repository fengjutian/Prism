import {ArrowUp, Download, Folder, FileText} from "lucide-react";
import {useEffect, useState} from "react";
import {api, downloadWorkspaceFile} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {fileSize, time} from "../../../shared/format";
import {isImageArtifact} from "../../../shared/artifactMedia";
import {Button, Modal, Space, Spin} from "../../../shared/ui/kit";
import {useUi} from "../../../stores/ui";
import type {WorkspaceEntry, WorkspaceListing} from "../../../types";

/**
 * 智能体工作目录的文件浏览器。
 *
 * 数据来自 `GET /agents/{id}/workspace`（只读、按授权目录过滤）。
 * 外观对齐资源管理器：面包屑 + 文件夹/文件列表；图片点开直接看大图。
 */
export function WorkspaceBrowser({agentId}: {agentId: string}) {
  const {t, language} = usePreferences();
  const [path, setPath] = useState("");
  const [listing, setListing] = useState<WorkspaceListing | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [preview, setPreview] = useState<{name: string; url: string} | null>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: retry 是重新拉取的信号
  useEffect(() => {
    let active = true;
    setLoading(true);
    setFailed(false);
    void api
      .workspaceListing(agentId, path)
      .then((value) => {
        if (active) setListing(value);
      })
      .catch((error) => {
        if (!active) return;
        setFailed(true);
        useUi.getState().handle(error);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [agentId, path, retry]);

  async function previewImage(entry: WorkspaceEntry) {
    try {
      const blob = await api.workspaceFile(agentId, entry.path);
      setPreview({name: entry.name, url: URL.createObjectURL(blob)});
    } catch (error) {
      useUi.getState().handle(error);
    }
  }

  function closePreview() {
    if (preview) URL.revokeObjectURL(preview.url);
    setPreview(null);
  }

  async function download(entry: WorkspaceEntry) {
    try {
      await downloadWorkspaceFile(agentId, entry.path, entry.name);
    } catch (error) {
      useUi.getState().handle(error);
    }
  }

  const segments = listing?.path && listing.path !== "." ? listing.path.split("/") : [];
  const parent = segments.length ? segments.slice(0, -1).join("/") : "";

  return (
    <div className="workspace-browser">
      <div className="workspace-breadcrumb">
        <button type="button" onClick={() => setPath("")} title={listing?.root}>
          {listing?.root || t("工作目录")}
        </button>
        {segments.map((segment, index) => (
          <span key={`${segment}-${index}`} className="workspace-crumb">
            <span aria-hidden="true">/</span>
            <button
              type="button"
              onClick={() => setPath(segments.slice(0, index + 1).join("/"))}
            >
              {segment}
            </button>
          </span>
        ))}
      </div>

      {failed ? (
        <Button onClick={() => setRetry((value) => value + 1)}>{t("重试")}</Button>
      ) : loading && !listing ? (
        <Spin />
      ) : (
        <ul className="workspace-list">
          <li className="workspace-row workspace-head" aria-hidden="true">
            <span className="workspace-meta">{t("名称")}</span>
            <span className="workspace-meta">{t("大小")}</span>
            <span className="workspace-meta">{t("修改时间")}</span>
            <span />
          </li>
          {segments.length > 0 && (
            <li className="workspace-row workspace-row-up">
              <button type="button" className="workspace-name" onClick={() => setPath(parent)}>
                <ArrowUp size={15} aria-hidden="true" /> {t("上一级")}
              </button>
            </li>
          )}
          {listing?.entries.map((entry) => (
            <li key={entry.path} className={`workspace-row workspace-${entry.type}`}>
              {entry.type === "dir" ? (
                <button type="button" className="workspace-name" onClick={() => setPath(entry.path)}>
                  <Folder size={15} aria-hidden="true" /> {entry.name}
                </button>
              ) : (
                <span className="workspace-name">
                  <FileText size={15} aria-hidden="true" /> {entry.name}
                </span>
              )}
              <span className="workspace-meta">
                {entry.type === "file" ? fileSize(entry.size ?? 0) : t("文件夹")}
              </span>
              <span className="workspace-meta">
                {entry.modified_at ? time(entry.modified_at, language) : ""}
              </span>
              <Space size={4} className="workspace-actions">
                {entry.type === "file" && isImageArtifact(entry.path) && (
                  <Button size="small" onClick={() => void previewImage(entry)}>
                    {t("预览")}
                  </Button>
                )}
                {entry.type === "file" && (
                  <Button size="small" onClick={() => void download(entry)}>
                    <Download size={13} aria-hidden="true" /> {t("下载")}
                  </Button>
                )}
              </Space>
            </li>
          ))}
          {listing && !listing.entries.length && <li className="muted">{t("这个文件夹是空的。")}</li>}
        </ul>
      )}
      {!loading && listing?.truncated && <p className="muted">{t("条目太多，只显示了一部分。")}</p>}

      <Modal
        open={preview !== null}
        title={preview?.name}
        footer={null}
        width={960}
        onCancel={closePreview}
      >
        {preview && <img className="artifact-image-large" src={preview.url} alt={preview.name} />}
      </Modal>
    </div>
  );
}
