import {Button as ShadButton, Input as ShadInput} from "../../../shared/ui/shadcn";
import {useEffect, useId, useRef, useState} from "react";
import {Paperclip} from "lucide-react";
import {usePreferences} from "../../../preferences/Preferences";

const IMAGE_SUFFIXES = new Set([".png", ".jpg", ".jpeg", ".webp"]);
const DOCUMENT_SUFFIXES = ".txt,.md,.markdown,.csv,.log,.rst,.html,.htm,.pdf,.docx,.xlsx";
const ALL_SUFFIXES = [DOCUMENT_SUFFIXES, ...IMAGE_SUFFIXES].join(",");
const suffixes = new Set(ALL_SUFFIXES.split(","));
const MAX_FILES = 3;
const MAX_BYTES = 1024 * 1024;

function ImageThumbnail({file}: {file: File}) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const preview = URL.createObjectURL(file);
    setUrl(preview);
    return () => URL.revokeObjectURL(preview);
  }, [file]);
  return url ? <img className="attachment-thumbnail" src={url} alt="" /> : null;
}

function suffix(name: string) {
  const dot = name.lastIndexOf(".");
  return dot < 0 ? "" : name.slice(dot).toLowerCase();
}

export function ComposerAttachments({
  files,
  disabled,
  supportsImages,
  onChange,
  onError,
}: {
  files: File[];
  disabled: boolean;
  supportsImages: boolean;
  onChange: (files: File[]) => void;
  onError: (message: string) => void;
}) {
  const {t, language} = usePreferences();
  const hintId = useId();
  const size = new Intl.NumberFormat(language, {maximumFractionDigits: 1});
  // Upload 一次选择多个文件会逐个回调，先攒一拍再统一校验
  const picker = useRef<HTMLInputElement>(null);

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
      if (!suffixes.has(suffix(file.name))) {
        onError(t("不支持此附件类型：{0}", file.name));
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
              <ShadButton
                type="button"
                className="composer-attachment-button"
                disabled={disabled}
                aria-label={t("移除附件 {0}", file.name)}
                onClick={() => onChange(files.filter((_, i) => i !== index))}
              >
                ×
              </ShadButton>
            </li>
          ))}
        </ul>
      )}
      <ShadInput
        ref={picker}
        type="file"
        hidden
        multiple
        disabled={disabled || files.length >= MAX_FILES}
        accept={supportsImages ? ALL_SUFFIXES : DOCUMENT_SUFFIXES}
        onChange={(event) => {
          addFiles(Array.from(event.currentTarget.files ?? []));
          event.currentTarget.value = "";
        }}
      />
      <ShadButton
        type="button"
        className="composer-attachment-button"
        disabled={disabled || files.length >= MAX_FILES}
        onClick={() => picker.current?.click()}
        aria-describedby={hintId}
      >
        <Paperclip size={16} aria-hidden="true" />
        {t("添加附件")}
      </ShadButton>
      <span className="attachment-hint muted" id={hintId}>
        {t(supportsImages ? "支持文档和图片" : "仅支持文档")}
      </span>
    </section>
  );
}
