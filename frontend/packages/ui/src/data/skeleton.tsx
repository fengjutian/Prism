import type {CSSProperties} from "react";
import {cx} from "../internal/cx";

/**
 * 骨架屏占位：加载中先占住版面，避免数据到达时整页跳动。
 *
 * 用法：
 * ```tsx
 * <Skeleton width={120} />                  // 一行文本占位
 * <Skeleton width={40} height={40} radius={999} />  // 头像
 * ```
 * 需要整段骨架时用 `Skeleton.Group` 包一层，交给调用方控制间距。
 */
export type SkeletonProps = {
  width?: number | string;
  height?: number | string;
  /** 圆角；传 999 就是圆形（头像占位）。 */
  radius?: number | string;
  className?: string;
  style?: CSSProperties;
};

export function Skeleton({width = "100%", height = 12, radius = 6, className, style}: SkeletonProps) {
  return (
    <span
      className={cx("ui-skeleton", className)}
      style={{width, height, borderRadius: radius, ...style}}
      aria-hidden="true"
    />
  );
}

/** 多行文本骨架：最后一行略短，更像真实段落。 */
export function SkeletonText({lines = 3, className}: {lines?: number; className?: string}) {
  return (
    <span className={cx("ui-skeleton-text", className)} aria-hidden="true">
      {Array.from({length: Math.max(1, lines)}, (_, index) => (
        <Skeleton key={index} width={index === lines - 1 ? "60%" : "100%"} />
      ))}
    </span>
  );
}
