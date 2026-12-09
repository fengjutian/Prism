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
import {Spin} from "./spin";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";

export type ListItemProps = {
  actions?: ReactNode[];
  style?: CSSProperties;
  onClick?: () => void;
  className?: string;
  children?: ReactNode;
  key?: string | number;
};
function ListItemMeta({
  title,
  description,
  avatar,
}: {
  title?: ReactNode;
  description?: ReactNode;
  avatar?: ReactNode;
}) {
  return (
    <div className="ui-list-meta">
      {avatar && <span className="ui-list-avatar">{avatar}</span>}
      <div className="ui-list-meta-body">
        {title && <div className="ui-list-meta-title">{title}</div>}
        {description && <div className="ui-list-meta-description">{description}</div>}
      </div>
    </div>
  );
}
function ListItemBase({actions, onClick, className, children, style}: ListItemProps) {
  return (
    <li className={cx("ui-list-item", onClick && "is-clickable", className)} style={style} onClick={onClick}>
      <div className="ui-list-item-main">{children}</div>
      {actions && actions.length > 0 && (
        <ul className="ui-list-item-actions">
          {actions.map((action, index) => (
            <li key={index}>{action}</li>
          ))}
        </ul>
      )}
    </li>
  );
}
const ListItem = Object.assign(ListItemBase, {Meta: ListItemMeta});

type ListProps<T> = {
  dataSource?: T[];
  header?: ReactNode;
  renderItem?: (item: T, index: number) => ReactNode;
  loading?: boolean;
  size?: Size;
  locale?: {emptyText?: ReactNode};
  split?: boolean;
  className?: string;
  style?: CSSProperties;
  children?: ReactNode;
  "aria-label"?: string;
};
function ListRoot<T>({
  dataSource = [],
  renderItem,
  loading,
  size = "middle",
  locale,
  split = true,
  className,
  style,
  children,
  header,
}: ListProps<T>) {
  return (
    <div className={cx("ui-list", `ui-list-${size}`, !split && "no-split", className)} style={style}>
      {header && <div className="ui-list-header">{header}</div>}
      {loading && dataSource.length > 0 && (
        <div className="ui-list-loading">
          <Spin />
        </div>
      )}
      {dataSource.length === 0 ? (
        loading ? (
          <div className="ui-card-loading">
            <Spin />
          </div>
        ) : (
          (locale?.emptyText ?? children)
        )
      ) : (
        <ul className="ui-list-items">
          {dataSource.map((item, index) => (
            <FragmentRow key={index}>{renderItem?.(item, index)}</FragmentRow>
          ))}
        </ul>
      )}
    </div>
  );
}
function FragmentRow({children}: {children: ReactNode}) {
  return <>{children}</>;
}
export const List = Object.assign(ListRoot, {Item: ListItem});

/* ------------------------------------------------------------------ */
/* Tabs                                                                */
/* ------------------------------------------------------------------ */
