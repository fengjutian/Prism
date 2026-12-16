import type {CSSProperties, ElementType, HTMLAttributes, ReactNode} from "react";
import {cx} from "../internal/cx";

type BoxProps = HTMLAttributes<HTMLElement> & {
  as?: ElementType;
  gap?: CSSProperties["gap"];
  align?: CSSProperties["alignItems"];
};
export function Stack({as: Component = "div", gap = 12, align, className, style, ...props}: BoxProps) {
  return (
    <Component {...props} className={cx("ui-stack", className)} style={{gap, alignItems: align, ...style}} />
  );
}
export function Inline({
  as: Component = "div",
  gap = 8,
  align = "center",
  className,
  style,
  ...props
}: BoxProps) {
  return (
    <Component {...props} className={cx("ui-inline", className)} style={{gap, alignItems: align, ...style}} />
  );
}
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
  className,
  ...props
}: HTMLAttributes<HTMLElement> & {as?: ElementType; muted?: boolean}) {
  return <Component {...props} className={cx("ui-text", muted && "is-muted", className)} />;
}
