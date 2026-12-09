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

const EMPTY_SIMPLE = "ui-empty-simple";

const EmptyBase = function Empty({
  image,
  description,
  children,
  className,
}: {
  image?: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  // image 传 EMPTY_SIMPLE → 紧凑无图版；传节点 → 原样渲染；不传 → 默认插画。
  const simple = image === EMPTY_SIMPLE;
  return (
    <div className={cx("ui-empty", simple && "ui-empty-simple", className)}>
      {image && !simple ? (
        <span className="ui-empty-image" aria-hidden="true">
          {image}
        </span>
      ) : simple ? (
        <span className="ui-empty-image" aria-hidden="true">
          <Inbox size={26} strokeWidth={1.1} />
        </span>
      ) : (
        <span className="ui-empty-image" aria-hidden="true">
          <Inbox size={38} strokeWidth={1.2} />
        </span>
      )}
      {description && <div className="ui-empty-description">{description}</div>}
      {children}
    </div>
  );
};
export const Empty = Object.assign(EmptyBase, {PRESENTED_IMAGE_SIMPLE: EMPTY_SIMPLE});

export function Avatar({
  size = 32,
  shape = "circle",
  style,
  children,
  className,
}: {
  size?: number | "small" | "default" | "large";
  shape?: "circle" | "square";
  style?: CSSProperties;
  children?: ReactNode;
  className?: string;
}) {
  const px = typeof size === "number" ? size : size === "small" ? 24 : size === "large" ? 40 : 32;
  return (
    <span
      className={cx("ui-avatar", `ui-avatar-${shape}`, className)}
      style={{width: px, height: px, fontSize: Math.round(px * 0.42), ...style}}
    >
      {children}
    </span>
  );
}
