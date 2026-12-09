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

export function Popconfirm({
  title,
  description,
  onConfirm,
  okText,
  cancelText,
  danger = false,
  children,
  disabled,
}: {
  title?: ReactNode;
  description?: ReactNode;
  onConfirm?: () => void;
  okText?: ReactNode;
  cancelText?: ReactNode;
  danger?: boolean;
  children: ReactNode;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  const locale = useUiLocale();
  return (
    <span
      ref={anchorRef}
      className="ui-popconfirm-anchor"
      onClick={() => {
        if (!disabled) setOpen(true);
      }}
    >
      {children}
      <Floating
        anchor={anchorRef.current}
        open={open}
        onClose={() => setOpen(false)}
        className="ui-popconfirm"
        width={240}
      >
        <div className="ui-popconfirm-title">{title}</div>
        {description && <div className="ui-popconfirm-description">{description}</div>}
        <div className="ui-popconfirm-actions">
          <Button size="small" onClick={() => setOpen(false)}>
            {cancelText ?? locale.cancel}
          </Button>
          <Button
            size="small"
            type="primary"
            danger={danger}
            onClick={() => {
              setOpen(false);
              onConfirm?.();
            }}
          >
            {okText ?? locale.confirm}
          </Button>
        </div>
      </Floating>
    </span>
  );
}
