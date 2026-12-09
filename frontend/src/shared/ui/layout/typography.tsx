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

function Title({
  level = 1,
  className,
  children,
  style,
}: {
  level?: 1 | 2 | 3 | 4 | 5;
  className?: string;
  children?: ReactNode;
  style?: CSSProperties;
}) {
  return (
    <div
      className={cx("ui-title", `ui-title-${level}`, className)}
      style={style}
      role="heading"
      aria-level={level}
    >
      {children}
    </div>
  );
}
function Paragraph({
  type,
  className,
  children,
  style,
}: {
  type?: "secondary";
  className?: string;
  children?: ReactNode;
  style?: CSSProperties;
}) {
  return (
    <p className={cx("ui-paragraph", type && `ui-text-${type}`, className)} style={style}>
      {children}
    </p>
  );
}
function Text({
  type,
  strong,
  code,
  ellipsis,
  className,
  children,
  style,
  title,
}: {
  type?: "secondary" | "warning" | "danger" | "success";
  strong?: boolean;
  code?: boolean;
  ellipsis?: boolean | {tooltip?: ReactNode};
  className?: string;
  children?: ReactNode;
  style?: CSSProperties;
  title?: string;
}) {
  const content = code ? <code className="ui-code">{children}</code> : children;
  return (
    <span
      className={cx(
        "ui-text",
        type && `ui-text-${type}`,
        strong && "ui-text-strong",
        (ellipsis === true || (typeof ellipsis === "object" && ellipsis)) && "ui-text-ellipsis",
        className,
      )}
      style={style}
      title={title ?? (typeof ellipsis === "object" ? String(children) : undefined)}
    >
      {content}
    </span>
  );
}
export const Typography = {Title, Paragraph, Text};
