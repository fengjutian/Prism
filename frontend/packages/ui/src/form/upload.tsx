/** 从 kit.tsx 拆出的表单分组：对外由 `@prism/ui` 统一导出。 */
import {cloneElement, isValidElement, useRef, useState} from "react";
import type {MouseEvent, ReactElement, ReactNode} from "react";
import {cx} from "../internal/cx";
import {Button} from "./button";

export type UploadProps = {
  accept?: string;
  multiple?: boolean;
  showUploadList?: boolean;
  disabled?: boolean;
  beforeUpload?: (file: File) => unknown;
  children?: ReactNode;
  trigger?: ReactNode;
  className?: string;
  "data-testid"?: string;
  drag?: boolean;
  onFiles?: (files: File[]) => void;
  maxSize?: number;
  onReject?: (file: File, reason: "size") => void;
};

type UploadTriggerProps = {
  onClick?: (event: MouseEvent<HTMLButtonElement>) => void;
  disabled?: boolean;
};

export function Upload({
  accept,
  multiple,
  disabled,
  beforeUpload,
  children,
  trigger: triggerOverride,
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
  const triggerContent = triggerOverride ?? children;
  const triggerChild = isValidElement(triggerContent)
    ? (triggerContent as ReactElement<UploadTriggerProps>)
    : null;
  const triggerProps = triggerChild?.props;
  const triggerIsButton =
    triggerChild != null && (triggerChild.type === "button" || triggerChild.type === Button);
  const triggerNode =
    triggerIsButton && triggerChild ? (
      cloneElement(triggerChild, {
        onClick: (event) => {
          triggerProps?.onClick?.(event);
          if (!disabled) inputRef.current?.click();
        },
        disabled: disabled || Boolean(triggerProps?.disabled),
      })
    ) : (
      <button
        type="button"
        className="ui-upload-trigger"
        disabled={disabled}
        onClick={() => {
          if (!disabled) inputRef.current?.click();
        }}
      >
        {triggerContent}
      </button>
    );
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
      {triggerNode}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Typography / Space / Tag / Alert / Empty / Avatar / Spin / Progress */
/* ------------------------------------------------------------------ */
