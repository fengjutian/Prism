/** 从 kit.tsx 拆出的浮层分组：对外仍由 `@ui/kit` 统一导出。 */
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
import {createPortal} from "react-dom";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Check, ChevronDown, X} from "lucide-react";
import {Button} from "../form/button";
import {cx} from "../internal/cx";
import {Floating} from "../internal/Floating";
import {useUiLocale} from "../internal/locale";

export function Modal({
  open,
  title,
  onCancel,
  onOk,
  okText,
  cancelText,
  confirmLoading,
  footer,
  width = 520,
  closable = true,
  children,
  className,
  maskClosable = true,
}: {
  open: boolean;
  title?: ReactNode;
  onCancel?: () => void;
  onOk?: () => void;
  okText?: ReactNode;
  cancelText?: ReactNode;
  confirmLoading?: boolean;
  footer?: ReactNode | null;
  width?: number | string;
  closable?: boolean;
  children?: ReactNode;
  className?: string;
  destroyOnHidden?: boolean;
  maskClosable?: boolean;
}) {
  const locale = useUiLocale();
  return (
    <BaseDialog.Root
      open={open}
      disablePointerDismissal={!maskClosable}
      onOpenChange={(next) => {
        if (!next) onCancel?.();
      }}
    >
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="ui-modal-backdrop" />
        <BaseDialog.Popup className={cx("ui-modal", className)} style={{width}}>
          {(title || closable) && (
            <header className="ui-modal-head">
              <BaseDialog.Title className="ui-modal-title">{title}</BaseDialog.Title>
              {closable && (
                <button type="button" className="ui-modal-close" aria-label={locale.close} onClick={onCancel}>
                  <X size={18} />
                </button>
              )}
            </header>
          )}
          <div className="ui-modal-body">{children}</div>
          {footer === null ? null : footer !== undefined ? (
            <footer className="ui-modal-foot">{footer}</footer>
          ) : (
            <footer className="ui-modal-foot">
              <Button onClick={onCancel}>{cancelText ?? locale.cancel}</Button>
              <Button type="primary" loading={confirmLoading} onClick={onOk}>
                {okText ?? locale.confirm}
              </Button>
            </footer>
          )}
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
