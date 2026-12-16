/** 从 kit.tsx 拆出的表单分组：对外由 `@prism/ui` 统一导出。 */
import {useRef} from "react";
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
};

export function Upload({accept, multiple, disabled, beforeUpload, children, className}: UploadProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  return (
    <span className={cx("ui-upload", className)}>
      <input
        ref={inputRef}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(event) => {
          const files = [...(event.target.files ?? [])];
          for (const file of files) beforeUpload?.(file);
          event.target.value = "";
        }}
      />
      <span
        onClick={() => {
          if (!disabled) inputRef.current?.click();
        }}
      >
        {children}
      </span>
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Typography / Space / Tag / Alert / Empty / Avatar / Spin / Progress */
/* ------------------------------------------------------------------ */
