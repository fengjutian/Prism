/** 从 kit.tsx 拆出的表单分组：对外仍由 `@ui/kit` 统一导出。 */
import {
  Children,
  cloneElement,
  isValidElement,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type {CSSProperties, ChangeEvent, ComponentProps, ReactElement, ReactNode} from "react";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Combobox} from "@base-ui/react/combobox";
import {Check, ChevronDown, Eye, EyeOff, Info, LoaderCircle, Search, TriangleAlert, X} from "lucide-react";
import {cx} from "../internal/cx";
import {Floating} from "../internal/Floating";
import type {Option, Size} from "../internal/types";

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
