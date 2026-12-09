/** 从 kit.tsx 拆出的分组模块：对外仍由 `@ui/kit` 统一导出。 */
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
import {Check, ChevronDown, ChevronLeft, ChevronRight, Info, Inbox, TriangleAlert, X} from "lucide-react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";

export function Alert({
  type = "info",
  showIcon,
  message,
  description,
  action,
  style,
  className,
}: {
  type?: "success" | "info" | "warning" | "error";
  showIcon?: boolean;
  message?: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  style?: CSSProperties;
  className?: string;
}) {
  return (
    <div className={cx("ui-alert", `ui-alert-${type}`, className)} style={style} role="alert">
      {showIcon && (
        <span className="ui-alert-icon" aria-hidden="true">
          {type === "success" ? (
            <Check size={16} />
          ) : type === "warning" ? (
            <TriangleAlert size={16} />
          ) : type === "error" ? (
            <X size={16} />
          ) : (
            <Info size={16} />
          )}
        </span>
      )}
      <div className="ui-alert-body">
        {message && <div className="ui-alert-message">{message}</div>}
        {description && <div className="ui-alert-description">{description}</div>}
        {action && <div className="ui-alert-action">{action}</div>}
      </div>
    </div>
  );
}
