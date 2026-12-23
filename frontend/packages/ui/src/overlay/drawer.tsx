import type {CSSProperties, ReactNode} from "react";
import {Drawer as BaseDrawer} from "@base-ui/react/drawer";
import {X} from "lucide-react";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";

export function Drawer({
  open,
  title,
  onClose,
  finalFocus,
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
  finalFocus?: () => HTMLElement | boolean;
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
    <BaseDrawer.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose?.();
      }}
    >
      <BaseDrawer.Portal keepMounted={destroyOnHidden === false}>
        <BaseDrawer.Backdrop className={cx("ui-drawer-backdrop", backdropClassName)} />
        <BaseDrawer.Viewport>
          <BaseDrawer.Popup
            finalFocus={finalFocus}
            className={cx("ui-drawer", `ui-drawer-${placement}`, className)}
            style={{width}}
          >
            <header className="ui-drawer-head">
              <BaseDrawer.Title className="ui-drawer-title">{title}</BaseDrawer.Title>
              {extra && <div className="ui-drawer-extra">{extra}</div>}
              <button type="button" className="ui-drawer-close" aria-label={locale.close} onClick={onClose}>
                <X size={18} />
              </button>
            </header>
            <div className="ui-drawer-body" style={styles?.body}>
              {children}
            </div>
          </BaseDrawer.Popup>
        </BaseDrawer.Viewport>
      </BaseDrawer.Portal>
    </BaseDrawer.Root>
  );
}
