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

export type TagColor =
  | "success"
  | "error"
  | "warning"
  | "blue"
  | "processing"
  | "purple"
  | "default"
  | "green"
  | "orange"
  | "red"
  | "gold";

export function Tag({
  color,
  children,
  className,
  style,
  onClick,
  bordered,
}: {
  /** 语义色；green/orange/red/gold 是 antd 风格别名，映射到 success/warning/error。 */
  color?: TagColor;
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
