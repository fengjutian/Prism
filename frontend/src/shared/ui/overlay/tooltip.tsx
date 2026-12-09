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

export function Tooltip({
  title,
  children,
  className,
  trigger,
}: {
  title?: ReactNode;
  children: ReactNode;
  className?: string;
  trigger?: string | string[];
}) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  if (title == null) return <>{children}</>;
  const triggers = Array.isArray(trigger) ? trigger : trigger ? [trigger] : ["hover", "focus"];
  const byHover = triggers.includes("hover");
  const byFocus = triggers.includes("focus");
  const byClick = triggers.includes("click");
  return (
    <span
      ref={anchorRef}
      className={cx("ui-tooltip-anchor", className)}
      onMouseEnter={byHover ? () => setOpen(true) : undefined}
      onMouseLeave={byHover ? () => setOpen(false) : undefined}
      onFocus={byFocus ? () => setOpen(true) : undefined}
      onBlur={byFocus ? () => setOpen(false) : undefined}
      onClick={byClick ? () => setOpen((prev) => !prev) : undefined}
    >
      {children}
      <Floating anchor={anchorRef.current} open={open} onClose={() => setOpen(false)} className="ui-tooltip">
        {title}
      </Floating>
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Menu                                                                */
/* ------------------------------------------------------------------ */
