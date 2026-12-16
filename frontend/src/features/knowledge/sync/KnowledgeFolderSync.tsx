import {useState} from "react";
import {FolderOpen, RefreshCw} from "lucide-react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {Modal} from "@prism/ui";
import {Button} from "@prism/ui";
import type {KnowledgeFolderSyncEntry} from "../../../types";
import {planFolderSync, sha256} from "./folderSync";
import type {SyncFile} from "./folderSync";
import {
  chooseKnowledgeDirectory,
  localKnowledgeDestination,
  readLocalKnowledgeFile,
} from "../local-files/localDirectory";
import type {LocalKnowledgeDirectory} from "../local-files/localDirectory";

interface SyncPreview {
  directory: LocalKnowledgeDirectory;
  sourceKey: string;
  plan: ReturnType<typeof planFolderSync>;
  firstSync: boolean;
}

const formatError = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function KnowledgeFolderSync({
  baseId,
  parent,
  onClose,
  onSynced,
}: {
  baseId: string;
  parent: string;
  onClose: () => void;
  onSynced: () => void;
}) {
  const {t} = usePreferences();
  const [preview, setPreview] = useState<SyncPreview | null>(null);
  const [message, setMessage] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [removeMissing, setRemoveMissing] = useState(false);

  async function prepare() {
    if (busy) return;
    setBusy(true);
    setMessage("");
    setErrors([]);
    setRemoveMissing(false);
    setPreview(null);
    try {
      const directory = await chooseKnowledgeDirectory();
      if (!directory) return;
      const sourceKey = await sha256(new TextEncoder().encode(JSON.stringify([directory.path, parent])));
      const previous: KnowledgeFolderSyncEntry[] = [];
      for (let offset = 0; ; ) {
        const page = await api.knowledgeFolderSyncEntries(baseId, sourceKey, offset);
        previous.push(...page.items);
        offset += page.items.length;
        if (!page.items.length || offset >= page.total) break;
      }
      const files: SyncFile[] = [];
      const failures: string[] = [];
      for (const {relativePath} of directory.files) {
        try {
          const bytes = await readLocalKnowledgeFile(directory.path, relativePath);
          files.push({relativePath, digest: await sha256(bytes)});
        } catch (error) {
          failures.push(`${relativePath} · ${formatError(error)}`);
        }
      }
      setErrors(failures);
      setPreview({
        directory,
        sourceKey,
        plan: planFolderSync(directory, files, previous, !!failures.length),
        firstSync: previous.length === 0,
      });
    } catch (error) {
      setErrors([formatError(error)]);
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (!preview || busy) return;
    const {directory, sourceKey, plan} = preview;
    setBusy(true);
    const failures = [...errors];
    let queued = 0;
    let removed = 0;
    for (const {relativePath, digest} of [...plan.added, ...plan.changed]) {
      try {
        const bytes = await readLocalKnowledgeFile(directory.path, relativePath);
        if ((await sha256(bytes)) !== digest) throw new Error(t("文件在预览后已变化，请重新同步。"));
        const {filename} = localKnowledgeDestination(relativePath);
        const result = await api.syncKnowledgeFolderFile(
          baseId,
          sourceKey,
          relativePath,
          parent,
          new File([bytes], filename),
        );
        if (result.status === "queued") queued += 1;
      } catch (error) {
        failures.push(`${relativePath} · ${formatError(error)}`);
      }
    }
    if (removeMissing && !failures.length) {
      for (const entry of plan.removed) {
        try {
          await api.removeKnowledgeFolderSyncFile(baseId, sourceKey, entry);
          removed += 1;
        } catch (error) {
          failures.push(`${entry.sync_relative_path} · ${formatError(error)}`);
        }
      }
    }
    setErrors(failures);
    setMessage(t("已提交索引 {0} 项，已从库中移除 {1} 项，失败 {2} 项。", queued, removed, failures.length));
    setPreview(null);
    setRemoveMissing(false);
    setBusy(false);
    onSynced();
  }

  return (
    <Modal
      footer={null}
      open
      wide
      title={t("同步本地文件夹")}
      closeLabel={t("关闭")}
      closeDisabled={busy}
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <div className="knowledge-folder-sync">
        <small className="muted">
          {t("目标目录")} · {parent || t("根目录")}
        </small>
        <Button
          size="small"
          loading={busy && !preview}
          disabled={busy}
          icon={<FolderOpen size={15} aria-hidden="true" />}
          onClick={() => void prepare()}
        >
          {t("选择本地文件夹")}
        </Button>
        {message && <p role="status">{message}</p>}
        {!!errors.length && (
          <ul className="knowledge-source-preview" aria-label={t("同步失败项")}>
            {errors.map((error) => (
              <li key={error}>{error}</li>
            ))}
          </ul>
        )}
        {preview && (
          <>
            <small className="muted">{preview.directory.path}</small>
            <p>
              {t(
                "新增 {0} 项，修改 {1} 项，未变化 {2} 项，本地已移除 {3} 项。",
                preview.plan.added.length,
                preview.plan.changed.length,
                preview.plan.unchanged,
                preview.plan.removed.length,
              )}
            </p>
            {preview.firstSync && (
              <small className="muted">{t("首次同步会建立独立记录，之前手动导入的文件不会自动关联。")}</small>
            )}
            {preview.plan.deletionBlocked && (
              <p role="status">{t("文件夹扫描不完整，本次不会移除知识库文档。")}</p>
            )}
            {!!preview.plan.removed.length && (
              <>
                <ul className="knowledge-source-preview" aria-label={t("本地已移除")}>
                  {preview.plan.removed.map((item) => (
                    <li key={item.id}>{item.sync_relative_path}</li>
                  ))}
                </ul>
                <label className="knowledge-sync-remove">
                  <input
                    type="checkbox"
                    checked={removeMissing}
                    disabled={busy}
                    onChange={(event) => setRemoveMissing(event.target.checked)}
                  />
                  {t("同时从知识库移除以上文档")}
                </label>
              </>
            )}
            <Button
              type="primary"
              loading={busy}
              disabled={
                busy ||
                !(
                  preview.plan.added.length + preview.plan.changed.length ||
                  (removeMissing && preview.plan.removed.length)
                )
              }
              icon={<RefreshCw size={15} aria-hidden="true" />}
              onClick={() => void apply()}
            >
              {t("执行同步")}
            </Button>
          </>
        )}
      </div>
    </Modal>
  );
}
