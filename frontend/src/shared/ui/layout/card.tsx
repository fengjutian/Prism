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
import {Spin} from "../data/spin";
import type {Size} from "../internal/types";

export function Card({
  title,
  extra,
  size = "middle",
  loading,
  className,
  style,
  children,
}: {
  title?: ReactNode;
  extra?: ReactNode;
  size?: Size;
  loading?: boolean;
  className?: string;
  style?: CSSProperties;
  children?: ReactNode;
}) {
  return (
    <section className={cx("ui-card", `ui-card-${size}`, className)} style={style}>
      {(title || extra) && (
        <header className="ui-card-head">
          <div className="ui-card-head-title">{title}</div>
          {extra && <div className="ui-card-extra">{extra}</div>}
        </header>
      )}
      <div className="ui-card-body">
        {loading ? (
          <div className="ui-card-loading">
            <Spin />
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
