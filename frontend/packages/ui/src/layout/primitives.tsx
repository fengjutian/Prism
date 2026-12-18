import type {CSSProperties, ElementType, HTMLAttributes, ReactNode} from "react";
import {cx} from "../internal/cx";
import {Tooltip} from "../overlay/tooltip";

type BoxProps = HTMLAttributes<HTMLElement> & {
  as?: ElementType;
  gap?: CSSProperties["gap"];
  size?: number | "small" | "middle" | "large" | [number, number];
  align?: CSSProperties["alignItems"];
  direction?: "horizontal" | "vertical";
  wrap?: boolean;
};
export function Stack({as: Component = "div", gap = 12, align, className, style, ...props}: BoxProps) {
  return (
    <Component {...props} className={cx("ui-stack", className)} style={{gap, alignItems: align, ...style}} />
  );
}
export function Inline({
  as: Component = "div",
  gap,
  size = 8,
  align = "center",
  direction = "horizontal",
  wrap,
  className,
  style,
  ...props
}: BoxProps) {
  return (
    <Component
      {...props}
      className={cx("ui-inline", className)}
      style={{
        gap:
          gap ??
          (Array.isArray(size)
            ? `${size[0]}px ${size[1]}px`
            : typeof size === "number"
              ? size
              : size === "large"
                ? 24
                : size === "small"
                  ? 6
                  : 12),
        alignItems: align,
        flexDirection: direction === "vertical" ? "column" : "row",
        flexWrap: wrap ? "wrap" : undefined,
        ...style,
      }}
    />
  );
}
Inline.Compact = function InlineCompact(props: BoxProps) {
  return <Inline {...props} gap={0} />;
};
export function Heading({
  level = 2,
  children,
  className,
  ...props
}: HTMLAttributes<HTMLHeadingElement> & {level?: 1 | 2 | 3 | 4 | 5 | 6; children?: ReactNode}) {
  const Component = `h${level}` as ElementType;
  return (
    <Component {...props} className={cx("ui-heading", className)}>
      {children}
    </Component>
  );
}
export function Text({
  as: Component = "span",
  muted,
  type,
  strong,
  code,
  ellipsis,
  className,
  children,
  ...props
}: HTMLAttributes<HTMLElement> & {
  as?: ElementType;
  muted?: boolean;
  type?: "secondary" | "warning" | "danger" | "success";
  strong?: boolean;
  code?: boolean;
  ellipsis?: boolean | {tooltip?: ReactNode};
}) {
  const tooltip = typeof ellipsis === "object" ? ellipsis.tooltip : undefined;
  const text = (
    <Component
      {...props}
      className={cx(
        "ui-text",
        (muted || type === "secondary") && "is-muted",
        type && `ui-text-${type}`,
        strong && "ui-text-strong",
        ellipsis && "ui-text-ellipsis",
        className,
      )}
    >
      {code ? <code className="ui-code">{children}</code> : children}
    </Component>
  );
  return tooltip != null && tooltip !== "" ? <Tooltip title={tooltip}>{text}</Tooltip> : text;
}
