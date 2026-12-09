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
import {cx} from "../internal/cx";

export function Space({
  size = 8,
  direction = "horizontal",
  wrap,
  align = "center",
  style,
  className,
  children,
}: {
  size?: number | "small" | "middle" | "large" | [number, number];
  direction?: "horizontal" | "vertical";
  wrap?: boolean;
  align?: CSSProperties["alignItems"];
  style?: CSSProperties;
  className?: string;
  children?: ReactNode;
}) {
  const gap = typeof size === "number" ? size : size === "large" ? 24 : size === "small" ? 6 : 12;
  return (
    <div
      className={cx("ui-space", direction === "vertical" && "is-vertical", wrap && "is-wrap", className)}
      style={{gap: Array.isArray(size) ? `${size[0]}px ${size[1]}px` : gap, alignItems: align, ...style}}
    >
      {children}
    </div>
  );
}
function Compact({
  style,
  className,
  children,
}: {
  style?: CSSProperties;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <div className={cx("ui-space-compact", className)} style={style}>
      {children}
    </div>
  );
}
Space.Compact = Compact;
