import type {CSSProperties, ReactNode} from "react";
import {cx} from "../internal/cx";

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
