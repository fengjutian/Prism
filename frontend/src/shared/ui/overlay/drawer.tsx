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
