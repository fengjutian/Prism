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
import {Check, ChevronDown, ChevronLeft, ChevronRight, Inbox, TriangleAlert, X} from "lucide-react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";

export function Tag({
  color,
  children,
  className,
  style,
  onClick,
  bordered,
}: {
  color?: "success" | "error" | "warning" | "blue" | "processing" | "default" | string;
  children?: ReactNode;
  className?: string;
  style?: CSSProperties;
  onClick?: () => void;
  bordered?: boolean;
}) {
  return (
    <span
      className={cx("ui-tag", bordered === false && "ui-tag-plain", color && `ui-tag-${color}`, className)}
      style={style}
      onClick={onClick}
    >
      {children}
    </span>
  );
}
