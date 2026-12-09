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

export function Progress({
  percent = 0,
  showInfo = true,
  size,
  strokeColor,
  status,
  className,
}: {
  percent?: number;
  showInfo?: boolean;
  size?: "small" | "middle";
  strokeColor?: string;
  /** exception 让进度条转为危险色（如配额用满），success 转为成功色。 */
  status?: "normal" | "success" | "exception" | "active";
  className?: string;
}) {
  const value = Math.max(0, Math.min(100, percent));
  const tone = status === "exception" ? "var(--danger)" : status === "success" ? "var(--success)" : undefined;
  return (
    <div className={cx("ui-progress", size && `ui-progress-${size}`, status && `is-${status}`, className)}>
      <div className="ui-progress-track">
        <div className="ui-progress-bar" style={{width: `${value}%`, background: strokeColor ?? tone}} />
      </div>
      {showInfo && <span className="ui-progress-text">{Math.round(value)}%</span>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Card / Descriptions / Statistic                                     */
/* ------------------------------------------------------------------ */

export type DescriptionsItem = {key?: string | number; label?: ReactNode; children?: ReactNode};
export function Descriptions({
  items = [],
  column = 1,
  bordered,
  size,
  className,
}: {
  items?: DescriptionsItem[];
  column?: number;
  bordered?: boolean;
  size?: Size;
  className?: string;
}) {
  return (
    <dl
      className={cx(
        "ui-descriptions",
        bordered && "is-bordered",
        size && `ui-descriptions-${size}`,
        className,
      )}
      style={{gridTemplateColumns: `repeat(${Math.max(1, column)},minmax(0,1fr))`}}
    >
      {items.map((item, index) => (
        <div className="ui-description" key={String(item.key ?? index)}>
          {item.label != null && <dt>{item.label}</dt>}
          <dd>{item.children}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Statistic({
  title,
  value,
  className,
}: {
  title?: ReactNode;
  value?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("ui-statistic", className)}>
      <span className="ui-statistic-title">{title}</span>
      <span className="ui-statistic-value">{value}</span>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Table                                                               */
/* ------------------------------------------------------------------ */
