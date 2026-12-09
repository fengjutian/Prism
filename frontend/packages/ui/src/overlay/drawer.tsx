import type {CSSProperties, ReactNode} from "react";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {X} from "lucide-react";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";

export function Drawer({
  open,
  title,
  onClose,
  width = 420,
  placement = "right",
  children,
  className,
  backdropClassName,
  styles,
  destroyOnHidden,
  extra,
}: {
  open: boolean;
  title?: ReactNode;
  onClose?: () => void;
  width?: number | string;
  placement?: "left" | "right";
  children?: ReactNode;
  className?: string;
  backdropClassName?: string;
  styles?: {body?: CSSProperties};
  destroyOnHidden?: boolean;
  extra?: ReactNode;
}) {
  const locale = useUiLocale();
  return (
    <BaseDialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose?.();
      }}
    >
      <BaseDialog.Portal keepMounted={destroyOnHidden === false}>
        <BaseDialog.Backdrop className={cx("ui-drawer-backdrop", backdropClassName)} />
        <BaseDialog.Popup className={cx("ui-drawer", `ui-drawer-${placement}`, className)} style={{width}}>
          <header className="ui-drawer-head">
            <BaseDialog.Title className="ui-drawer-title">{title}</BaseDialog.Title>
            {extra && <div className="ui-drawer-extra">{extra}</div>}
            <button type="button" className="ui-drawer-close" aria-label={locale.close} onClick={onClose}>
              <X size={18} />
            </button>
          </header>
          <div className="ui-drawer-body" style={styles?.body}>
            {children}
          </div>
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
