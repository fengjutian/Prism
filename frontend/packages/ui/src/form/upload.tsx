/** 从 kit.tsx 拆出的表单分组：对外由 `@prism/ui` 统一导出。 */
import {useRef, useState} from "react";
import type {ReactNode} from "react";
import {cx} from "../internal/cx";

export type UploadProps = {
  accept?: string;
  multiple?: boolean;
  showUploadList?: boolean;
  disabled?: boolean;
  beforeUpload?: (file: File) => unknown;
  children?: ReactNode;
  className?: string;
  "data-testid"?: string;
  drag?: boolean;
  onFiles?: (files: File[]) => void;
  maxSize?: number;
  onReject?: (file: File, reason: "size") => void;
};

export function Upload({
  accept,
  multiple,
  disabled,
  beforeUpload,
  children,
  className,
  drag,
  onFiles,
  maxSize,
  onReject,
}: UploadProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const receive = (files: File[]) => {
    const accepted = files.filter((file) => {
      if (maxSize != null && file.size > maxSize) {
        onReject?.(file, "size");
        return false;
      }
      return true;
    });
    for (const file of accepted) beforeUpload?.(file);
    onFiles?.(accepted);
  };
  return (
    <div
      role="group"
      className={cx("ui-upload", drag && "ui-upload-drag", dragging && "is-dragging", className)}
      onDragOver={(event) => {
        if (!drag || disabled) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => {
        if (!drag || disabled) return;
        event.preventDefault();
        setDragging(false);
        receive([...event.dataTransfer.files]);
      }}
    >
      <input
        ref={inputRef}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(event) => {
          const files = [...(event.target.files ?? [])];
          receive(files);
          event.target.value = "";
        }}
      />
      <button
        type="button"
        className="ui-upload-trigger"
        disabled={disabled}
        onClick={() => {
          if (!disabled) inputRef.current?.click();
        }}
      >
        {children}
      </button>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Typography / Space / Tag / Alert / Empty / Avatar / Spin / Progress */
/* ------------------------------------------------------------------ */
