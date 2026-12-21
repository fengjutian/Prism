import {Button, FilePicker, ImagePreview} from "@prism/ui";
import {useEffect, useId, useImperativeHandle, useState, type Ref} from "react";
import {usePreferences} from "../../../preferences/Preferences";

const IMAGE_SUFFIXES = new Set([".png", ".jpg", ".jpeg", ".webp"]);
const MAX_FILES = 3;
const MAX_BYTES = 1024 * 1024;

function ImageThumbnail({file}: {file: File}) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const preview = URL.createObjectURL(file);
    setUrl(preview);
    return () => URL.revokeObjectURL(preview);
  }, [file]);
  return url ? <ImagePreview className="attachment-thumbnail" src={url} alt="" /> : null;
}

function suffix(name: string) {
  const dot = name.lastIndexOf(".");
  return dot < 0 ? "" : name.slice(dot).toLowerCase();
}

export function ComposerAttachments({
  addFilesRef,
  files,
  disabled,
  supportsImages,
  onChange,
  onError,
}: {
  addFilesRef?: Ref<(next: File[]) => void>;
  files: File[];
  disabled: boolean;
  supportsImages: boolean;
  onChange: (files: File[]) => void;
  onError: (message: string) => void;
}) {
  const {t, language} = usePreferences();
  const hintId = useId();
  const size = new Intl.NumberFormat(language, {maximumFractionDigits: 1});
  useImperativeHandle(addFilesRef, () => addFiles);

  function addFiles(next: File[]) {
    if (!next.length || disabled) return;
    if (next.length + files.length > MAX_FILES) {
      onError(t("最多添加 3 个附件。"));
      return;
    }
    for (const file of next) {
      if (!supportsImages && IMAGE_SUFFIXES.has(suffix(file.name))) {
        onError(t("当前模型未启用图片输入。"));
        return;
      }
      if (!file.size || file.size > MAX_BYTES) {
        onError(t("附件不能为空，且单个文件不能超过 1 MiB。"));
        return;
      }
    }
    onChange([...files, ...next]);
  }

  return (
    <section className="composer-attachments" aria-label={t("附件")}>
      {files.length > 0 && (
        <ul>
          {files.map((file, index) => (
            <li key={`${index}-${file.name}`}>
              {IMAGE_SUFFIXES.has(suffix(file.name)) && <ImageThumbnail file={file} />}
              <span>
                {file.name} · {size.format(file.size / 1024)} KiB
              </span>
              <Button
                type="button"
                className="composer-attachment-button"
                disabled={disabled}
                aria-label={t("移除附件 {0}", file.name)}
                onClick={() => onChange(files.filter((_, i) => i !== index))}
              >
                ×
              </Button>
            </li>
          ))}
        </ul>
      )}
      <FilePicker multiple disabled={disabled || files.length >= MAX_FILES} onFiles={addFiles}>
        {t("添加附件")}
      </FilePicker>
      <span className="attachment-hint muted" id={hintId}>
        {t(supportsImages ? "支持文档、图片和其他附件" : "支持文档和其他附件")}
      </span>
    </section>
  );
}
