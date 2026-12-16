import type {ReactNode} from "react";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {X} from "lucide-react";
import {Button} from "../form/button";
import {cx} from "../internal/cx";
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
  onOpenChange,
  wide,
  closeDisabled,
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
  onOpenChange?: (open: boolean) => void;
  wide?: boolean;
  closeLabel?: string;
  closeDisabled?: boolean;
}) {
  const locale = useUiLocale();
  return (
    <BaseDialog.Root
      open={open}
      disablePointerDismissal={!maskClosable}
      onOpenChange={(next) => {
        onOpenChange?.(next);
        if (!next) onCancel?.();
      }}
    >
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="ui-modal-backdrop" />
        <BaseDialog.Popup className={cx("ui-modal", className)} style={{width: wide ? 880 : width}}>
          {(title || closable) && (
            <header className="ui-modal-head">
              <BaseDialog.Title className="ui-modal-title">{title}</BaseDialog.Title>
              {closable && (
                <button
                  type="button"
                  disabled={closeDisabled}
                  className="ui-modal-close"
                  aria-label={locale.close}
                  onClick={onCancel ?? (() => onOpenChange?.(false))}
                >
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
