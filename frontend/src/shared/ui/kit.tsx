import {
  cloneElement,
  createContext,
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
import {createPortal} from "react-dom";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Combobox} from "@base-ui/react/combobox";
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Eye,
  EyeOff,
  Info,
  Inbox,
  LoaderCircle,
  Search,
  TriangleAlert,
  X,
} from "lucide-react";
import "./kit.css";
import {cx} from "./internal/cx";
import {Floating} from "./internal/Floating";
import {ToastContext} from "./internal/toast";
import type {MessageApi, Toast} from "./internal/toast";
import type {Option, Size} from "./internal/types";

export type {Option, Size} from "./internal/types";

import {AutoComplete} from "./form/autocomplete";
import {Button} from "./form/button";
import {Checkbox} from "./form/checkbox";
import {Field} from "./form/field";
import {Input} from "./form/input";
import {Select} from "./form/select";
import {Slider} from "./form/slider";
import {Switch} from "./form/switch";
import {Upload} from "./form/upload";
import type {ButtonProps} from "./form/button";
import type {InputProps} from "./form/input";
import type {SelectProps} from "./form/select";
import type {UploadProps} from "./form/upload";
import {Spin} from "./data/spin";
import {Card} from "./layout/card";
import {Grid} from "./layout/grid";
import {Space} from "./layout/space";
import {Typography} from "./layout/typography";
import {Collapse} from "./nav/collapse";
import {Menu} from "./nav/menu";
import type {MenuItem} from "./nav/menu";
import {Tabs} from "./nav/tabs";
import type {TabItem} from "./nav/tabs";

export {
  AutoComplete,
  Button,
  Card,
  Checkbox,
  Collapse,
  Field,
  Grid,
  Input,
  Menu,
  Select,
  Slider,
  Space,
  Spin,
  Switch,
  Tabs,
  Typography,
  Upload,
};
export type {ButtonProps, InputProps, SelectProps, UploadProps};
export type {MenuItem, TabItem};

/* ------------------------------------------------------------------ */
/* 基础工具                                                            */
/* ------------------------------------------------------------------ */

/* ------------------------------------------------------------------ */
/* Button                                                              */
/* ------------------------------------------------------------------ */

export function Tag({
  color,
  children,
  className,
  style,
  onClick,
  bordered,
}: {
  color?: "success" | "error" | "warning" | "blue" | "processing" | "default" | string;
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

export function Alert({
  type = "info",
  showIcon,
  message,
  description,
  action,
  style,
  className,
}: {
  type?: "success" | "info" | "warning" | "error";
  showIcon?: boolean;
  message?: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  style?: CSSProperties;
  className?: string;
}) {
  return (
    <div className={cx("ui-alert", `ui-alert-${type}`, className)} style={style} role="alert">
      {showIcon && (
        <span className="ui-alert-icon" aria-hidden="true">
          {type === "success" ? (
            <Check size={16} />
          ) : type === "warning" ? (
            <TriangleAlert size={16} />
          ) : type === "error" ? (
            <X size={16} />
          ) : (
            <Info size={16} />
          )}
        </span>
      )}
      <div className="ui-alert-body">
        {message && <div className="ui-alert-message">{message}</div>}
        {description && <div className="ui-alert-description">{description}</div>}
        {action && <div className="ui-alert-action">{action}</div>}
      </div>
    </div>
  );
}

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

export function Progress({
  percent = 0,
  showInfo = true,
  size,
  strokeColor,
  status,
  className,
}: {
  percent?: number;
  showInfo?: boolean;
  size?: "small" | "middle";
  strokeColor?: string;
  /** exception 让进度条转为危险色（如配额用满），success 转为成功色。 */
  status?: "normal" | "success" | "exception" | "active";
  className?: string;
}) {
  const value = Math.max(0, Math.min(100, percent));
  const tone = status === "exception" ? "var(--danger)" : status === "success" ? "var(--success)" : undefined;
  return (
    <div className={cx("ui-progress", size && `ui-progress-${size}`, status && `is-${status}`, className)}>
      <div className="ui-progress-track">
        <div className="ui-progress-bar" style={{width: `${value}%`, background: strokeColor ?? tone}} />
      </div>
      {showInfo && <span className="ui-progress-text">{Math.round(value)}%</span>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Card / Descriptions / Statistic                                     */
/* ------------------------------------------------------------------ */

export type DescriptionsItem = {key?: string | number; label?: ReactNode; children?: ReactNode};
export function Descriptions({
  items = [],
  column = 1,
  bordered,
  size,
  className,
}: {
  items?: DescriptionsItem[];
  column?: number;
  bordered?: boolean;
  size?: Size;
  className?: string;
}) {
  return (
    <dl
      className={cx(
        "ui-descriptions",
        bordered && "is-bordered",
        size && `ui-descriptions-${size}`,
        className,
      )}
      style={{gridTemplateColumns: `repeat(${Math.max(1, column)},minmax(0,1fr))`}}
    >
      {items.map((item, index) => (
        <div className="ui-description" key={String(item.key ?? index)}>
          {item.label != null && <dt>{item.label}</dt>}
          <dd>{item.children}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Statistic({
  title,
  value,
  className,
}: {
  title?: ReactNode;
  value?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("ui-statistic", className)}>
      <span className="ui-statistic-title">{title}</span>
      <span className="ui-statistic-value">{value}</span>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Table                                                               */
/* ------------------------------------------------------------------ */

export type ColumnType<T> = {
  title?: ReactNode;
  dataIndex?: keyof T | string;
  key?: string;
  width?: number | string;
  align?: "left" | "right" | "center";
  render?: (value: any, record: T, index: number) => ReactNode;
  ellipsis?: boolean | {tooltip?: boolean};
};
export type TableColumnsType<T = any> = ColumnType<T>[];

export type TableProps<T> = {
  columns: TableColumnsType<T>;
  dataSource?: T[];
  rowKey: keyof T | ((record: T) => string);
  loading?: boolean;
  /** false 或不传 = 不渲染分页；传对象 = 在表格底部渲染分页条（数据分页由调用方处理）。 */
  pagination?:
    | false
    | {
        current?: number;
        pageSize?: number;
        total?: number;
        onChange?: (page: number, pageSize: number) => void;
        pageSizeOptions?: number[];
        showTotal?: (total: number) => ReactNode;
      };
  scroll?: {x?: number | string};
  locale?: {emptyText?: ReactNode};
  onRow?: (record: T, index: number) => {onClick?: () => void};
  rowClassName?: (record: T, index: number) => string;
  size?: Size;
  style?: CSSProperties;
  className?: string;
  "aria-label"?: string;
};

export function Table<T extends object>({
  columns,
  dataSource = [],
  rowKey,
  loading,
  pagination,
  scroll,
  locale,
  onRow,
  rowClassName,
  size = "middle",
  style,
  className,
  "aria-label": ariaLabel,
}: TableProps<T>) {
  // 先收窄成独立常量，避免在 onChange 回调里丢失 pagination 的类型收窄。
  const pageBar = pagination ? pagination : null;
  const keyOf = (record: T, index: number) =>
    typeof rowKey === "function" ? rowKey(record) : String((record as any)[rowKey] ?? index);
  return (
    <div className={cx("ui-table-wrap", size && `ui-table-${size}`, className)} style={style}>
      <div className="ui-table-scroll" style={scroll?.x ? {overflowX: "auto"} : undefined}>
        <table
          className="ui-table"
          aria-label={ariaLabel}
          style={scroll?.x ? {minWidth: scroll.x} : undefined}
        >
          <thead>
            <tr>
              {columns.map((column, index) => (
                <th
                  key={String(column.key ?? column.dataIndex ?? index)}
                  style={{width: column.width, textAlign: column.align}}
                >
                  {column.title}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {dataSource.length === 0 ? (
              <tr className="ui-table-empty-row">
                <td colSpan={Math.max(1, columns.length)}>
                  {loading ? (
                    <div className="ui-card-loading">
                      <Spin />
                    </div>
                  ) : (
                    (locale?.emptyText ?? <Empty description="暂无数据" />)
                  )}
                </td>
              </tr>
            ) : (
              dataSource.map((record, index) => {
                const row = onRow?.(record, index) ?? {};
                return (
                  <tr
                    key={keyOf(record, index)}
                    className={rowClassName?.(record, index)}
                    onClick={row.onClick}
                    style={row.onClick ? {cursor: "pointer"} : undefined}
                  >
                    {columns.map((column, cellIndex) => {
                      const raw = column.dataIndex == null ? undefined : (record as any)[column.dataIndex];
                      const content = column.render ? column.render(raw, record, index) : raw;
                      return (
                        <td
                          key={String(column.key ?? column.dataIndex ?? cellIndex)}
                          style={{textAlign: column.align, width: column.width}}
                        >
                          {column.ellipsis ? (
                            <span
                              className="ui-cell-ellipsis"
                              title={typeof raw === "string" ? raw : undefined}
                            >
                              {content}
                            </span>
                          ) : (
                            content
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      {loading && dataSource.length > 0 && (
        <div className="ui-table-loading">
          <Spin />
        </div>
      )}
      {pageBar ? (
        <Pagination
          current={pageBar.current ?? 1}
          pageSize={pageBar.pageSize ?? 20}
          total={pageBar.total ?? dataSource.length}
          onChange={(page, pageSize) => pageBar.onChange?.(page, pageSize)}
          pageSizeOptions={pageBar.pageSizeOptions}
          showTotal={pageBar.showTotal}
        />
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Pagination                                                          */
/* ------------------------------------------------------------------ */

export type PaginationProps = {
  current: number;
  pageSize: number;
  total: number;
  /** 页码或每页条数变化时回调。改了每页条数时 page 一律回到 1。 */
  onChange: (page: number, pageSize: number) => void;
  pageSizeOptions?: number[];
  showTotal?: (total: number) => ReactNode;
  className?: string;
};

/** 页码序列：首尾两页 + 当前页附近，中间折叠成省略号。 */
function pageWindow(current: number, pages: number): (number | "gap")[] {
  if (pages <= 7) return Array.from({length: pages}, (_, index) => index + 1);
  const wanted = new Set([1, pages, current - 1, current, current + 1]);
  const visible = [...wanted].filter((page) => page >= 1 && page <= pages).sort((a, b) => a - b);
  const out: (number | "gap")[] = [];
  visible.forEach((page, index) => {
    if (index > 0 && page - visible[index - 1] > 1) out.push("gap");
    out.push(page);
  });
  return out;
}

/**
 * 分页器。**只管显示当前页**，取数是调用方的事（服务端分页时 total 由后端给）。
 */
export function Pagination({
  current,
  pageSize,
  total,
  onChange,
  pageSizeOptions = [10, 20, 50],
  showTotal,
  className,
}: PaginationProps) {
  const pages = Math.max(1, Math.ceil(total / Math.max(1, pageSize)));
  const safeCurrent = Math.min(Math.max(1, current), pages);
  const go = (page: number) => onChange(Math.min(Math.max(1, page), pages), pageSize);
  return (
    <div className={cx("ui-pagination", className)}>
      {showTotal && <span className="ui-pagination-total">{showTotal(total)}</span>}
      <select
        className="ui-pagination-size"
        value={pageSize}
        aria-label="每页条数"
        onChange={(event) => onChange(1, Number(event.target.value))}
      >
        {pageSizeOptions.map((size) => (
          <option key={size} value={size}>
            {size} 条/页
          </option>
        ))}
      </select>
      <button
        type="button"
        className="ui-pagination-step"
        onClick={() => go(safeCurrent - 1)}
        disabled={safeCurrent <= 1}
        aria-label="上一页"
      >
        <ChevronLeft size={16} />
      </button>
      {pageWindow(safeCurrent, pages).map((item, index) =>
        item === "gap" ? (
          <span key={`gap-${index}`} className="ui-pagination-gap">
            …
          </span>
        ) : (
          <button
            key={item}
            type="button"
            className={cx("ui-pagination-page", item === safeCurrent && "is-active")}
            aria-current={item === safeCurrent ? "page" : undefined}
            onClick={() => go(item)}
          >
            {item}
          </button>
        ),
      )}
      <button
        type="button"
        className="ui-pagination-step"
        onClick={() => go(safeCurrent + 1)}
        disabled={safeCurrent >= pages}
        aria-label="下一页"
      >
        <ChevronRight size={16} />
      </button>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* List                                                                */
/* ------------------------------------------------------------------ */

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

export function Modal({
  open,
  title,
  onCancel,
  onOk,
  okText = "确定",
  cancelText = "取消",
  confirmLoading,
  footer,
  width = 520,
  closable = true,
  children,
  className,
  maskClosable = true,
}: {
  open: boolean;
  title?: ReactNode;
  onCancel?: () => void;
  onOk?: () => void;
  okText?: ReactNode;
  cancelText?: ReactNode;
  confirmLoading?: boolean;
  footer?: ReactNode | null;
  width?: number | string;
  closable?: boolean;
  children?: ReactNode;
  className?: string;
  destroyOnHidden?: boolean;
  maskClosable?: boolean;
}) {
  return (
    <BaseDialog.Root
      open={open}
      disablePointerDismissal={!maskClosable}
      onOpenChange={(next) => {
        if (!next) onCancel?.();
      }}
    >
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="ui-modal-backdrop" />
        <BaseDialog.Popup className={cx("ui-modal", className)} style={{width}}>
          {(title || closable) && (
            <header className="ui-modal-head">
              <BaseDialog.Title className="ui-modal-title">{title}</BaseDialog.Title>
              {closable && (
                <button type="button" className="ui-modal-close" aria-label="关闭" onClick={onCancel}>
                  <X size={18} />
                </button>
              )}
            </header>
          )}
          <div className="ui-modal-body">{children}</div>
          {footer === null ? null : footer !== undefined ? (
            <footer className="ui-modal-foot">{footer}</footer>
          ) : (
            <footer className="ui-modal-foot">
              <Button onClick={onCancel}>{cancelText}</Button>
              <Button type="primary" loading={confirmLoading} onClick={onOk}>
                {okText}
              </Button>
            </footer>
          )}
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}

export type ConfirmOptions = {
  title: ReactNode;
  description?: ReactNode;
  okText?: ReactNode;
  cancelText?: ReactNode;
  /** 确认按钮用危险色（删除类操作）。 */
  danger?: boolean;
};

type ConfirmRequest = ConfirmOptions & {resolve: (ok: boolean) => void};

let confirmBridge: ((request: ConfirmRequest) => void) | null = null;

/**
 * 命令式确认框，替代 `window.confirm`：跟随主题、可 i18n、支持危险色。
 *
 * 需要外层有 `<App>`（`UIApp`）提供宿主；未挂载时退化为原生 `window.confirm`，
 * 这样单测或独立渲染的组件也不会炸。
 *
 * ```ts
 * if (!(await confirmDialog({title: t("确定删除？"), danger: true}))) return;
 * ```
 */
export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
  return new Promise((resolve) => {
    if (!confirmBridge) {
      resolve(window.confirm(typeof options.title === "string" ? options.title : ""));
      return;
    }
    confirmBridge({...options, resolve});
  });
}

export function Drawer({
  open,
  title,
  onClose,
  width = 420,
  placement = "right",
  children,
  className,
  backdropClassName,
  styles,
  destroyOnHidden,
  extra,
}: {
  open: boolean;
  title?: ReactNode;
  onClose?: () => void;
  width?: number | string;
  placement?: "left" | "right";
  children?: ReactNode;
  className?: string;
  backdropClassName?: string;
  styles?: {body?: CSSProperties};
  destroyOnHidden?: boolean;
  extra?: ReactNode;
}) {
  return (
    <BaseDialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose?.();
      }}
    >
      <BaseDialog.Portal keepMounted={destroyOnHidden === false}>
        <BaseDialog.Backdrop className={cx("ui-drawer-backdrop", backdropClassName)} />
        <BaseDialog.Popup className={cx("ui-drawer", `ui-drawer-${placement}`, className)} style={{width}}>
          <header className="ui-drawer-head">
            <BaseDialog.Title className="ui-drawer-title">{title}</BaseDialog.Title>
            {extra && <div className="ui-drawer-extra">{extra}</div>}
            <button type="button" className="ui-drawer-close" aria-label="关闭" onClick={onClose}>
              <X size={18} />
            </button>
          </header>
          <div className="ui-drawer-body" style={styles?.body}>
            {children}
          </div>
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}

export function Dropdown({
  children,
  menu,
}: {
  children: ReactNode;
  menu: {items: {key: string; label: ReactNode}[]; onClick?: ({key}: {key: string}) => void};
}) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  return (
    <span ref={anchorRef} className="ui-dropdown-anchor" onClick={() => setOpen((next) => !next)}>
      {children}
      <Floating anchor={anchorRef.current} open={open} onClose={() => setOpen(false)} className="ui-dropdown">
        {menu.items.map((item) => (
          <button
            type="button"
            key={item.key}
            className="ui-dropdown-item"
            onClick={() => {
              menu.onClick?.({key: item.key});
              setOpen(false);
            }}
          >
            {item.label}
          </button>
        ))}
      </Floating>
    </span>
  );
}

export function Popconfirm({
  title,
  description,
  onConfirm,
  okText = "确定",
  cancelText = "取消",
  danger = false,
  children,
  disabled,
}: {
  title?: ReactNode;
  description?: ReactNode;
  onConfirm?: () => void;
  okText?: ReactNode;
  cancelText?: ReactNode;
  danger?: boolean;
  children: ReactNode;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  return (
    <span
      ref={anchorRef}
      className="ui-popconfirm-anchor"
      onClick={() => {
        if (!disabled) setOpen(true);
      }}
    >
      {children}
      <Floating
        anchor={anchorRef.current}
        open={open}
        onClose={() => setOpen(false)}
        className="ui-popconfirm"
        width={240}
      >
        <div className="ui-popconfirm-title">{title}</div>
        {description && <div className="ui-popconfirm-description">{description}</div>}
        <div className="ui-popconfirm-actions">
          <Button size="small" onClick={() => setOpen(false)}>
            {cancelText}
          </Button>
          <Button
            size="small"
            type="primary"
            danger={danger}
            onClick={() => {
              setOpen(false);
              onConfirm?.();
            }}
          >
            {okText}
          </Button>
        </div>
      </Floating>
    </span>
  );
}

export function Tooltip({
  title,
  children,
  className,
  trigger,
}: {
  title?: ReactNode;
  children: ReactNode;
  className?: string;
  trigger?: string | string[];
}) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  if (title == null) return <>{children}</>;
  const triggers = Array.isArray(trigger) ? trigger : trigger ? [trigger] : ["hover", "focus"];
  const byHover = triggers.includes("hover");
  const byFocus = triggers.includes("focus");
  const byClick = triggers.includes("click");
  return (
    <span
      ref={anchorRef}
      className={cx("ui-tooltip-anchor", className)}
      onMouseEnter={byHover ? () => setOpen(true) : undefined}
      onMouseLeave={byHover ? () => setOpen(false) : undefined}
      onFocus={byFocus ? () => setOpen(true) : undefined}
      onBlur={byFocus ? () => setOpen(false) : undefined}
      onClick={byClick ? () => setOpen((prev) => !prev) : undefined}
    >
      {children}
      <Floating anchor={anchorRef.current} open={open} onClose={() => setOpen(false)} className="ui-tooltip">
        {title}
      </Floating>
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Menu                                                                */
/* ------------------------------------------------------------------ */

export function UIApp({children}: {children: ReactNode}) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [confirmRequest, setConfirmRequest] = useState<ConfirmRequest | null>(null);
  // 把命令式 confirmDialog 接到本组件的 state 上：卸载时解绑，避免指向已卸载的 setState。
  useEffect(() => {
    confirmBridge = (request) => setConfirmRequest(request);
    return () => {
      confirmBridge = null;
    };
  }, []);
  const settleConfirm = (ok: boolean) => {
    setConfirmRequest((current) => {
      current?.resolve(ok);
      return null;
    });
  };
  const push = useCallback((type: Toast["type"], content: ReactNode) => {
    const id = Date.now() + Math.random();
    setToasts((items) => [...items, {id, type, content}]);
    window.setTimeout(() => setToasts((items) => items.filter((item) => item.id !== id)), 3200);
  }, []);
  const api = useMemo<MessageApi>(
    () => ({
      success: (content) => push("success", content),
      info: (content) => push("info", content),
      warning: (content) => push("warning", content),
      error: (content) => push("error", content),
    }),
    [push],
  );
  return (
    <ToastContext.Provider value={api}>
      {children}
      {createPortal(
        <div className="ui-toasts" aria-live="polite">
          {toasts.map((toast) => (
            <div key={toast.id} className={cx("ui-toast", `ui-toast-${toast.type}`)}>
              {toast.type === "success" ? (
                <Check size={16} />
              ) : toast.type === "error" ? (
                <X size={16} />
              ) : toast.type === "warning" ? (
                <TriangleAlert size={16} />
              ) : (
                <Info size={16} />
              )}
              <span>{toast.content}</span>
            </div>
          ))}
        </div>,
        document.body,
      )}
      <Modal
        open={confirmRequest !== null}
        title={confirmRequest?.title}
        onCancel={() => settleConfirm(false)}
        footer={
          <>
            <Button onClick={() => settleConfirm(false)}>{confirmRequest?.cancelText ?? "取消"}</Button>
            <Button type="primary" danger={confirmRequest?.danger} onClick={() => settleConfirm(true)}>
              {confirmRequest?.okText ?? "确定"}
            </Button>
          </>
        }
      >
        {confirmRequest?.description}
      </Modal>
    </ToastContext.Provider>
  );
}
function useAppMessage() {
  return {message: useContext(ToastContext)};
}
export const App = Object.assign(UIApp, {useApp: useAppMessage});

export type {CSSProperties, ReactNode};
