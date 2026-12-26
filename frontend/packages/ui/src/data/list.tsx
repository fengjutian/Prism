import type {CSSProperties, ReactNode} from "react";
import {Spin} from "./spin";
import {Skeleton} from "./skeleton";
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
    <li
      className={cx("ui-list-item", onClick && "is-clickable", className)}
      style={style}
      onClick={
        onClick
          ? (event) => {
              if (event.target instanceof Element && event.target.closest(".ui-list-item-actions")) return;
              onClick();
            }
          : undefined
      }
      role={onClick ? "button" : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={
        onClick
          ? (event) => {
              if (event.target !== event.currentTarget) return;
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                onClick();
              }
            }
          : undefined
      }
    >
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
  /** true = 转圈；skeleton = 用占位行。 */
  loading?: boolean | "skeleton";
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
      {loading === true && dataSource.length > 0 && (
        <div className="ui-list-loading">
          <Spin />
        </div>
      )}
      {dataSource.length === 0 ? (
        loading === "skeleton" ? (
          <div className="ui-list-skeleton">
            {Array.from({length: 4}, (_, rowIndex) => (
              <div key={rowIndex} className="ui-list-skeleton-row">
                <Skeleton width={36} height={36} radius={999} />
                <Skeleton width="70%" />
              </div>
            ))}
          </div>
        ) : loading ? (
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
