import {Disclosure, DisclosureSummary} from "@prism/ui";
import {Button, Input, Inline, Upload} from "@prism/ui";
import {ClipboardPaste, FolderOpen, Upload as UploadIcon} from "lucide-react";
import type {Dispatch, SetStateAction} from "react";
import {isTauri} from "../../../desktop/runtime";
import {usePreferences} from "../../../preferences/Preferences";
import type {LocalKnowledgeDirectory} from "../local-files/localDirectory";

export const acceptedKnowledgeFiles =
  ".txt,.md,.csv,.log,.html,.htm,.pdf,.docx,.xlsx,.ppt,.pptx,.png,.jpg,.jpeg,.tif,.tiff,.bmp";

export function KnowledgeCreateSources({
  busy,
  createFiles,
  setCreateFiles,
  localDirectory,
  setLocalDirectory,
  selectLocalDirectory,
  createTextOpen,
  setCreateTextOpen,
  createTextName,
  setCreateTextName,
  createText,
  setCreateText,
  importTotal,
  textIncomplete,
}: {
  busy: boolean;
  createFiles: File[];
  setCreateFiles: Dispatch<SetStateAction<File[]>>;
  localDirectory: LocalKnowledgeDirectory | null;
  setLocalDirectory: Dispatch<SetStateAction<LocalKnowledgeDirectory | null>>;
  selectLocalDirectory: () => Promise<void>;
  createTextOpen: boolean;
  setCreateTextOpen: (open: boolean) => void;
  createTextName: string;
  setCreateTextName: (name: string) => void;
  createText: string;
  setCreateText: (text: string) => void;
  importTotal: number;
  textIncomplete: boolean;
}) {
  const {t} = usePreferences();
  return (
    <fieldset className="knowledge-access knowledge-create-sources" disabled={busy}>
      <legend>{t("添加资料（可选）")}</legend>
      <Inline wrap className="knowledge-source-actions">
        <Upload
          accept={acceptedKnowledgeFiles}
          multiple
          disabled={busy}
          showUploadList={false}
          beforeUpload={(file) => {
            setCreateFiles((items) => [...items, file]);
            return false;
          }}
        >
          <Button size="small" icon={<UploadIcon size={15} aria-hidden="true" />}>
            {t("选择文件")}
          </Button>
        </Upload>
        {isTauri() && (
          <Button
            size="small"
            icon={<FolderOpen size={15} aria-hidden="true" />}
            onClick={() => void selectLocalDirectory()}
          >
            {t("选择目录")}
          </Button>
        )}
        <Button
          size="small"
          icon={<ClipboardPaste size={15} aria-hidden="true" />}
          onClick={() => setCreateTextOpen(true)}
        >
          {t("粘贴文本")}
        </Button>
      </Inline>
      {!!importTotal && <small className="muted">{t("待导入 {0} 项", importTotal)}</small>}
      {(createFiles.length > 0 || !!localDirectory?.files.length) && (
        <ul className="knowledge-source-preview" aria-label={t("待导入文件")}>
          {createFiles.map((file, index) => (
            <li key={`file-${index}`}>
              <span>{file.name}</span>
              <Button
                size="small"
                type="text"
                onClick={() => setCreateFiles((items) => items.filter((_, i) => i !== index))}
              >
                {t("移除")}
              </Button>
            </li>
          ))}
          {localDirectory?.files.map((file) => (
            <li key={file.relativePath}>
              <span>{file.relativePath}</span>
              <Button
                size="small"
                type="text"
                onClick={() =>
                  setLocalDirectory(
                    (current) =>
                      current && {
                        ...current,
                        files: current.files.filter((item) => item.relativePath !== file.relativePath),
                      },
                  )
                }
              >
                {t("移除")}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {(localDirectory?.skippedFiles ?? 0) > 0 && (
        <Disclosure>
          <DisclosureSummary>{t("已跳过 {0} 项", localDirectory?.skippedFiles ?? 0)}</DisclosureSummary>
          <ul className="knowledge-source-preview">
            {localDirectory?.skippedEntries?.map((item) => (
              <li key={item.relativePath}>
                {item.relativePath} ·{" "}
                {t(
                  {
                    symlink: "符号链接",
                    unsupported: "不支持的类型",
                    too_large: "超过 5 MB",
                    file_limit: "超过目录导入数量上限",
                  }[item.reason],
                )}
              </li>
            ))}
          </ul>
          {(localDirectory?.skippedEntries?.length ?? 0) < (localDirectory?.skippedFiles ?? 0) && (
            <small className="muted">{t("部分跳过项未列出。")}</small>
          )}
        </Disclosure>
      )}
      {createTextOpen && (
        <div className="stack">
          <label>
            {t("文档名称")}
            <Input
              value={createTextName}
              maxLength={200}
              onChange={(event) => setCreateTextName(event.target.value)}
            />
          </label>
          <label>
            {t("文本内容")}
            <Input.TextArea
              value={createText}
              rows={3}
              maxLength={500000}
              onChange={(event) => setCreateText(event.target.value)}
            />
          </label>
          {textIncomplete && <small className="muted">{t("请同时填写文档名称和正文。")}</small>}
          <Button
            size="small"
            type="text"
            onClick={() => {
              setCreateTextOpen(false);
              setCreateTextName("");
              setCreateText("");
            }}
          >
            {t("移除文本")}
          </Button>
        </div>
      )}
    </fieldset>
  );
}
