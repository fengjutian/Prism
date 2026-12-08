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

/* ------------------------------------------------------------------ */
/* 基础工具                                                            */
/* ------------------------------------------------------------------ */

function cx(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(" ");
}

export type Size = "small" | "middle" | "large";
export type Option = {value: string | number; label: ReactNode; disabled?: boolean};

/* ------------------------------------------------------------------ */
/* Button                                                              */
/* ------------------------------------------------------------------ */

type VisualType = "default" | "primary" | "text" | "link" | "dashed";

export type ButtonProps = Omit<ComponentProps<"button">, "type"> & {
  type?: VisualType | "button" | "submit" | "reset";
  variant?: VisualType;
  htmlType?: "button" | "submit" | "reset";
  danger?: boolean;
  loading?: boolean;
  size?: Size;
  block?: boolean;
  icon?: ReactNode;
};

export function Button({
  type = "button",
  variant,
  htmlType,
  danger,
  loading,
  size = "middle",
  block,
  icon,
  className,
  children,
  disabled,
  ...rest
}: ButtonProps) {
  const visual: VisualType =
    variant ?? (["primary", "text", "link", "dashed"].includes(type) ? (type as VisualType) : "default");
  const nativeType = htmlType ?? (type === "submit" || type === "reset" ? type : "button");
  return (
    <button
      {...rest}
      type={nativeType}
      disabled={disabled || loading}
      className={cx(
        "ui-button",
        `ui-button-${visual}`,
        `ui-button-${size}`,
        danger && "ui-button-danger",
        block && "ui-button-block",
        loading && "is-loading",
        className,
      )}
    >
      {loading ? <LoaderCircle className="ui-spin-icon" size={16} aria-hidden="true" /> : icon}
      {children != null && children !== "" ? <span>{children}</span> : null}
    </button>
  );
}

/* ------------------------------------------------------------------ */
/* Input / Field                                                       */
/* ------------------------------------------------------------------ */

export type InputProps = Omit<ComponentProps<"input">, "size" | "prefix"> & {
  allowClear?: boolean;
  size?: Size;
  prefix?: ReactNode;
  suffix?: ReactNode;
  onPressEnter?: () => void;
};

function InputBase({
  allowClear,
  size = "middle",
  prefix,
  suffix,
  className,
  value,
  onChange,
  onPressEnter,
  ...rest
}: InputProps) {
  const [inner, setInner] = useState(value ?? "");
  const current = value !== undefined ? value : inner;
  const clear = () => {
    setInner("");
    onChange?.({target: {value: ""}} as ChangeEvent<HTMLInputElement>);
  };
  return (
    <span className={cx("ui-input-wrap", `ui-input-${size}`, className)}>
      {prefix && <span className="ui-input-prefix">{prefix}</span>}
      <input
        {...rest}
        className="ui-input"
        value={current}
        onKeyDown={(event) => {
          rest.onKeyDown?.(event);
          if (event.key === "Enter") onPressEnter?.();
        }}
        onChange={(event) => {
          if (value === undefined) setInner(event.target.value);
          onChange?.(event);
        }}
      />
      {allowClear && String(current).length > 0 && (
        <button type="button" className="ui-input-clear" aria-label="清除" onClick={clear}>
          <X size={14} />
        </button>
      )}
      {suffix && <span className="ui-input-suffix">{suffix}</span>}
    </span>
  );
}

function PasswordInput(props: InputProps) {
  const [visible, setVisible] = useState(false);
  return (
    <InputBase
      {...props}
      type={visible ? "text" : "password"}
      suffix={
        <button
          type="button"
          className="ui-input-icon"
          aria-label={visible ? "隐藏密码" : "显示密码"}
          onClick={() => setVisible((next) => !next)}
        >
          {visible ? <EyeOff size={16} /> : <Eye size={16} />}
        </button>
      }
    />
  );
}

function TextAreaInput({
  className,
  showCount,
  maxLength,
  rows,
  ...rest
}: ComponentProps<"textarea"> & {showCount?: boolean}) {
  const [length, setLength] = useState(String(rest.value ?? "").length);
  return (
    <span className={cx("ui-textarea-wrap", className)}>
      <textarea
        {...rest}
        rows={rows}
        maxLength={maxLength}
        className="ui-textarea"
        onChange={(event) => {
          setLength(event.target.value.length);
          rest.onChange?.(event);
        }}
      />
      {showCount && (
        <span className="ui-textarea-count">
          {length}
          {maxLength ? ` / ${maxLength}` : ""}
        </span>
      )}
    </span>
  );
}

function SearchInput({
  onSearch,
  className,
  value,
  onChange,
  size: _size,
  allowClear: _allowClear,
  prefix: _prefix,
  suffix: _suffix,
  enterButton: _enterButton,
  loading,
  ...rest
}: InputProps & {onSearch?: (value: string) => void; enterButton?: ReactNode; loading?: boolean}) {
  return (
    <span className={cx("ui-input-wrap", "ui-input-search", className)}>
      <input
        {...rest}
        className="ui-input"
        value={value}
        onChange={onChange}
        onKeyDown={(event) => {
          if (event.key === "Enter") onSearch?.(String(value ?? ""));
        }}
      />
      <button
        type="button"
        className="ui-input-icon"
        aria-label="搜索"
        disabled={loading}
        onClick={() => onSearch?.(String(value ?? ""))}
      >
        {loading ? <LoaderCircle className="ui-spin-icon" size={16} /> : <Search size={16} />}
      </button>
    </span>
  );
}

export const Input = Object.assign(InputBase, {
  Password: PasswordInput,
  TextArea: TextAreaInput,
  Search: SearchInput,
});

export function Field({
  label,
  extra,
  error,
  children,
  htmlFor,
  className,
}: {
  label?: ReactNode;
  extra?: ReactNode;
  error?: ReactNode;
  children: ReactNode;
  htmlFor?: string;
  className?: string;
}) {
  const generatedId = useId();
  const controlId = htmlFor ?? `field-${generatedId}`;
  const control = isValidElement(children)
    ? cloneElement(children as ReactElement<Record<string, unknown>>, {
        id: controlId,
        "aria-label": typeof label === "string" ? label : undefined,
      })
    : children;
  return (
    <div className={cx("ui-field", className)}>
      {label && (
        <label className="ui-field-label" htmlFor={controlId}>
          {label}
        </label>
      )}
      {control}
      {extra && !error && <div className="ui-field-extra">{extra}</div>}
      {error && (
        <div className="ui-field-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Select                                                              */
/* ------------------------------------------------------------------ */

export type SelectProps = {
  value?: string | number | (string | number)[];
  onChange?: (value: any) => void;
  options?: Option[];
  placeholder?: string;
  disabled?: boolean;
  allowClear?: boolean;
  mode?: "multiple";
  style?: CSSProperties;
  className?: string;
  size?: Size;
  loading?: boolean;
  id?: string;
  label?: string;
  "aria-label"?: string;
  optionFilterProp?: string;
};

export function Select({
  value,
  onChange,
  options = [],
  placeholder = "请选择",
  disabled,
  allowClear,
  mode,
  style,
  className,
  size = "middle",
  id,
  label,
  "aria-label": ariaLabel,
  loading,
}: SelectProps) {
  const [open, setOpen] = useState(false);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popupRef = useRef<HTMLDivElement | null>(null);
  const multiple = mode === "multiple";
  const values: (string | number)[] = multiple
    ? Array.isArray(value)
      ? value
      : []
    : value === undefined || Array.isArray(value) || value === ""
      ? []
      : [value];
  const rootRef = useRef<HTMLDivElement | null>(null);
  const updateRect = useCallback(() => {
    if (triggerRef.current) setRect(triggerRef.current.getBoundingClientRect());
  }, []);

  useEffect(() => {
    if (!open) return;
    updateRect();
    const onScroll = () => updateRect();
    window.addEventListener("resize", onScroll);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("resize", onScroll);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, updateRect]);

  useEffect(() => {
    if (!open) return;
    const closeOnOutside = (event: MouseEvent) => {
      const target = event.target as Node;
      if (rootRef.current?.contains(target) || popupRef.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener("mousedown", closeOnOutside);
    return () => document.removeEventListener("mousedown", closeOnOutside);
  }, [open]);

  function choose(next: string | number) {
    if (multiple) {
      const set = new Set<string | number>(values);
      if (set.has(next)) set.delete(next);
      else set.add(next);
      onChange?.([...set]);
    } else {
      onChange?.(next);
      setOpen(false);
    }
  }

  const selectedLabels = options.filter((item) => values.includes(item.value));
  const display =
    selectedLabels.length === 0 ? (
      <span className="ui-select-placeholder">{placeholder}</span>
    ) : multiple ? (
      <span className="ui-select-tags">
        {selectedLabels.map((item) => (
          <span className="ui-select-tag" key={item.value}>
            {item.label}
            <span
              className="ui-select-tag-x"
              role="button"
              aria-label={`移除 ${String(item.label)}`}
              onClick={(event) => {
                event.stopPropagation();
                choose(item.value);
              }}
            >
              ×
            </span>
          </span>
        ))}
      </span>
    ) : (
      selectedLabels[0].label
    );

  return (
    <div
      ref={rootRef}
      className={cx("ui-select", `ui-select-${size}`, disabled && "is-disabled", className)}
      style={style}
      id={id}
    >
      <button
        ref={triggerRef}
        type="button"
        className="ui-select-trigger"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel ?? label}
        onClick={() => setOpen((next) => !next)}
      >
        <span className="ui-select-value">{display}</span>
        <span className="ui-select-actions">
          {loading ? <LoaderCircle className="ui-spin-icon" size={14} /> : null}
          {allowClear && values.length > 0 && (
            <span
              className="ui-select-clear"
              role="button"
              aria-label="清除"
              onClick={(event) => {
                event.stopPropagation();
                onChange?.(multiple ? [] : undefined);
              }}
            >
              <X size={14} />
            </span>
          )}
          <ChevronDown size={16} aria-hidden="true" />
        </span>
      </button>
      {open &&
        rect &&
        createPortal(
          <div
            ref={popupRef}
            className="ui-select-popup"
            role="listbox"
            style={{
              position: "fixed",
              left: rect.left,
              top: rect.bottom + 4,
              minWidth: rect.width,
              zIndex: 2200,
            }}
          >
            {options.length === 0 && <div className="ui-select-empty">没有可选值</div>}
            {options.map((item) => (
              <button
                type="button"
                key={item.value}
                role="option"
                aria-selected={values.includes(item.value)}
                disabled={item.disabled}
                className={cx("ui-select-option", values.includes(item.value) && "is-selected")}
                onClick={() => choose(item.value)}
              >
                <span>{item.label}</span>
                {values.includes(item.value) && <Check size={15} aria-hidden="true" />}
              </button>
            ))}
          </div>,
          document.body,
        )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Checkbox / Switch / Slider / AutoComplete                           */
/* ------------------------------------------------------------------ */

export function Checkbox({
  checked,
  onChange,
  disabled,
  children,
  className,
}: {
  checked?: boolean;
  onChange?: (event: ChangeEvent<HTMLInputElement>) => void;
  disabled?: boolean;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <label className={cx("ui-checkbox", disabled && "is-disabled", className)}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={onChange} />
      <span>{children}</span>
    </label>
  );
}

export function Switch({
  checked,
  onChange,
  disabled,
  loading,
  checkedChildren,
  unCheckedChildren,
  size,
}: {
  checked?: boolean;
  onChange?: (checked: boolean) => void;
  disabled?: boolean;
  loading?: boolean;
  checkedChildren?: ReactNode;
  unCheckedChildren?: ReactNode;
  size?: Size;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={!!checked}
      disabled={disabled || loading}
      className={cx("ui-switch", checked && "is-checked", `ui-switch-${size ?? "middle"}`)}
      onClick={() => onChange?.(!checked)}
    >
      <span className="ui-switch-track">
        <span className="ui-switch-thumb" />
        {checkedChildren && <span className="ui-switch-label is-on">{checkedChildren}</span>}
        {unCheckedChildren && <span className="ui-switch-label is-off">{unCheckedChildren}</span>}
      </span>
    </button>
  );
}

export function Slider({
  min = 0,
  max = 100,
  step = 1,
  value,
  defaultValue,
  onChange,
  onAfterChange,
  disabled,
  className,
  tooltip,
}: {
  min?: number;
  max?: number;
  step?: number;
  value?: number;
  defaultValue?: number;
  onChange?: (value: number) => void;
  onAfterChange?: (value: number) => void;
  disabled?: boolean;
  className?: string;
  tooltip?: {formatter?: (value: number) => string};
}) {
  const [inner, setInner] = useState(defaultValue ?? min);
  const current = value ?? inner;
  const input = (
    <input
      type="range"
      className={cx("ui-slider", className)}
      min={min}
      max={max}
      step={step}
      value={current}
      disabled={disabled}
      onChange={(event) => {
        const next = Number(event.target.value);
        setInner(next);
        onChange?.(next);
      }}
      onMouseUp={() => onAfterChange?.(current)}
      onTouchEnd={() => onAfterChange?.(current)}
    />
  );
  if (!tooltip) return input;
  // 有 tooltip 时才多包一层，不改变无 tooltip 场景的 DOM 结构。
  const percent = max > min ? ((current - min) / (max - min)) * 100 : 0;
  return (
    <span className="ui-slider-wrap">
      {input}
      <span
        className="ui-slider-tooltip"
        style={{left: `${Math.max(0, Math.min(100, percent))}%`}}
        aria-hidden="true"
      >
        {tooltip.formatter ? tooltip.formatter(current) : current}
      </span>
    </span>
  );
}

export function AutoComplete({
  options = [],
  value,
  onChange,
  onSelect,
  placeholder,
  className,
  disabled,
  ...rest
}: {
  options?: {value: string; label?: ReactNode}[];
  value?: string;
  onChange?: (value: string) => void;
  onSelect?: (value: string) => void;
  placeholder?: string;
  className?: string;
  disabled?: boolean;
} & Omit<ComponentProps<"input">, "value" | "onChange">) {
  return (
    <span className={cx("ui-autocomplete", className)}>
      <Combobox.Root
        items={options.map((item) => item.value)}
        filter={null}
        value={options.some((item) => item.value === value) ? value : null}
        inputValue={value ?? ""}
        disabled={disabled}
        onInputValueChange={(next) => onChange?.(next)}
        onValueChange={(next) => {
          if (next !== null) {
            onChange?.(next);
            onSelect?.(next);
          }
        }}
      >
        <Combobox.Input {...rest} className="ui-input" placeholder={placeholder} />
        {options.length > 0 && (
          <Combobox.Trigger className="ui-autocomplete-trigger" aria-label="展开模型列表">
            ▾
          </Combobox.Trigger>
        )}
        <Combobox.Portal>
          <Combobox.Positioner className="ui-autocomplete-positioner" sideOffset={4}>
            <Combobox.Popup className="ui-autocomplete-popup">
              <Combobox.List>
                {(item: string) => (
                  <Combobox.Item key={item} value={item} className="ui-select-option">
                    {item}
                  </Combobox.Item>
                )}
              </Combobox.List>
            </Combobox.Popup>
          </Combobox.Positioner>
        </Combobox.Portal>
      </Combobox.Root>
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Upload                                                              */
/* ------------------------------------------------------------------ */

export type UploadProps = {
  accept?: string;
  multiple?: boolean;
  showUploadList?: boolean;
  disabled?: boolean;
  beforeUpload?: (file: File) => unknown;
  children?: ReactNode;
  className?: string;
  "data-testid"?: string;
};

export function Upload({accept, multiple, disabled, beforeUpload, children, className}: UploadProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  return (
    <span className={cx("ui-upload", className)}>
      <input
        ref={inputRef}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(event) => {
          const files = [...(event.target.files ?? [])];
          for (const file of files) beforeUpload?.(file);
          event.target.value = "";
        }}
      />
      <span
        onClick={() => {
          if (!disabled) inputRef.current?.click();
        }}
      >
        {children}
      </span>
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Typography / Space / Tag / Alert / Empty / Avatar / Spin / Progress */
/* ------------------------------------------------------------------ */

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

export function Spin({size = "middle", className}: {size?: Size; className?: string}) {
  return (
    <span className={cx("ui-spin", `ui-spin-${size}`, className)} role="status" aria-label="加载中">
      <LoaderCircle className="ui-spin-icon" aria-hidden="true" />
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

export type TabItem = {
  key: string;
  label?: ReactNode;
  icon?: ReactNode;
  children?: ReactNode;
  disabled?: boolean;
};
export function Tabs({
  items,
  activeKey,
  defaultActiveKey,
  onChange,
  className,
  tabBarExtraContent,
}: {
  items: TabItem[];
  activeKey?: string;
  defaultActiveKey?: string;
  onChange?: (key: string) => void;
  className?: string;
  tabBarExtraContent?: ReactNode;
}) {
  const first = activeKey ?? defaultActiveKey ?? items.find((item) => !item.disabled)?.key ?? items[0]?.key;
  const [inner, setInner] = useState<string | undefined>(first);
  const current = activeKey ?? inner;
  const active = items.find((item) => item.key === current && !item.disabled) ?? items[0];
  return (
    <div className={cx("ui-tabs", className)}>
      <div className="ui-tabs-nav" role="tablist">
        <div className="ui-tabs-list">
          {items.map((item) => (
            <button
              type="button"
              key={item.key}
              role="tab"
              id={`tab-${item.key}`}
              aria-selected={item.key === active?.key}
              aria-controls={`panel-${item.key}`}
              disabled={item.disabled}
              className={cx("ui-tabs-tab", item.key === active?.key && "is-active")}
              onClick={() => {
                if (activeKey === undefined) setInner(item.key);
                onChange?.(item.key);
              }}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
        </div>
        {tabBarExtraContent && <div className="ui-tabs-extra">{tabBarExtraContent}</div>}
      </div>
      <div className="ui-tabs-content">
        {items.map((item) => (
          <div
            key={item.key}
            className="ui-tabs-pane"
            role="tabpanel"
            id={`panel-${item.key}`}
            aria-labelledby={`tab-${item.key}`}
            hidden={item.key !== active?.key}
          >
            {item.children}
          </div>
        ))}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Collapse                                                            */
/* ------------------------------------------------------------------ */

export function Collapse({
  items = [],
  defaultActiveKey,
  className,
}: {
  items: {key: string; label: ReactNode; children: ReactNode}[];
  defaultActiveKey?: string | string[];
  className?: string;
}) {
  const initial =
    defaultActiveKey == null ? [] : Array.isArray(defaultActiveKey) ? defaultActiveKey : [defaultActiveKey];
  const [open, setOpen] = useState<string[]>(initial);
  return (
    <div className={cx("ui-collapse", className)}>
      {items.map((item) => (
        <section key={item.key} className="ui-collapse-item">
          <button
            type="button"
            className="ui-collapse-header"
            aria-expanded={open.includes(item.key)}
            onClick={() =>
              setOpen((keys) =>
                keys.includes(item.key) ? keys.filter((key) => key !== item.key) : [...keys, item.key],
              )
            }
          >
            {item.label}
            <ChevronDown size={16} className="ui-collapse-arrow" />
          </button>
          {open.includes(item.key) && <div className="ui-collapse-body">{item.children}</div>}
        </section>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Overlays                                                            */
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

type FloatingProps = {
  anchor: HTMLElement | null;
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  className?: string;
  width?: number;
};
function Floating({anchor, open, onClose, children, className, width}: FloatingProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState({left: 0, top: 0});
  useLayoutEffect(() => {
    if (!open || !anchor) return;
    const rect = anchor.getBoundingClientRect();
    const height = ref.current?.offsetHeight ?? 0;
    const width_ = ref.current?.offsetWidth ?? width ?? 220;
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - width_ - 12));
    // 底部空间不够就向上展开，避免菜单被视口裁掉。
    const top =
      rect.bottom + 6 + height <= window.innerHeight - 8
        ? rect.bottom + 6
        : Math.max(8, rect.top - height - 6);
    setPos({left, top});
  }, [open, anchor, width]);
  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      const target = event.target as Node;
      if (ref.current?.contains(target) || anchor?.contains(target)) return;
      onClose();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onClose);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onClose);
    };
  }, [open, anchor, onClose]);
  if (!open) return null;
  return createPortal(
    <div
      ref={ref}
      className={cx("ui-popup", className)}
      style={{position: "fixed", left: pos.left, top: pos.top, zIndex: 2300, minWidth: width}}
    >
      {children}
    </div>,
    document.body,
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

export type MenuItem = {key: string; label: ReactNode; icon?: ReactNode; children?: MenuItem[]};
export function Menu({
  items,
  selectedKeys = [],
  openKeys = [],
  onOpenChange,
  onClick,
  className,
}: {
  items: MenuItem[];
  selectedKeys?: string[];
  openKeys?: string[];
  onOpenChange?: (keys: string[]) => void;
  onClick?: ({key}: {key: string}) => void;
  className?: string;
}) {
  return (
    <ul className={cx("ui-menu", className)} role="menu">
      {items.map((item) => {
        if (item.children) {
          const open = openKeys.includes(item.key);
          return (
            <li key={item.key} className={cx("ui-menu-group", open && "is-open")}>
              <button
                type="button"
                className="ui-menu-group-title"
                aria-expanded={open}
                onClick={() =>
                  onOpenChange?.(open ? openKeys.filter((key) => key !== item.key) : [...openKeys, item.key])
                }
              >
                <span>{item.label}</span>
                <ChevronDown size={15} className="ui-menu-chevron" />
              </button>
              {open && (
                <ul className="ui-menu-sub">
                  {item.children.map((child) => (
                    <li key={child.key}>
                      <button
                        type="button"
                        role="menuitem"
                        className={cx("ui-menu-item", selectedKeys.includes(child.key) && "is-selected")}
                        onClick={() => onClick?.({key: child.key})}
                      >
                        {child.icon}
                        <span>{child.label}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        }
        return (
          <li key={item.key}>
            <button
              type="button"
              role="menuitem"
              className={cx("ui-menu-item", selectedKeys.includes(item.key) && "is-selected")}
              onClick={() => onClick?.({key: item.key})}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/* ------------------------------------------------------------------ */
/* App / message / Grid                                                */
/* ------------------------------------------------------------------ */

type Toast = {id: number; type: "success" | "info" | "warning" | "error"; content: ReactNode};
type MessageApi = {
  success: (content: ReactNode) => void;
  info: (content: ReactNode) => void;
  warning: (content: ReactNode) => void;
  error: (content: ReactNode) => void;
};
const ToastContext = createContext<MessageApi>({
  success: () => {},
  info: () => {},
  warning: () => {},
  error: () => {},
});

export function UIApp({children}: {children: ReactNode}) {
  const [toasts, setToasts] = useState<Toast[]>([]);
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
    </ToastContext.Provider>
  );
}
function useAppMessage() {
  return {message: useContext(ToastContext)};
}
export const App = Object.assign(UIApp, {useApp: useAppMessage});

function useBreakpoint() {
  const query = (width: number) =>
    typeof window !== "undefined" && window.matchMedia(`(min-width:${width}px)`).matches;
  const [screens, setScreens] = useState(() => ({
    xs: true,
    sm: query(576),
    md: query(768),
    lg: query(992),
    xl: query(1200),
  }));
  useEffect(() => {
    const mqls = [576, 768, 992, 1200].map((width) => window.matchMedia(`(min-width:${width}px)`));
    const update = () =>
      setScreens({
        xs: true,
        sm: mqls[0].matches,
        md: mqls[1].matches,
        lg: mqls[2].matches,
        xl: mqls[3].matches,
      });
    mqls.forEach((mql) => {
      mql.addEventListener("change", update);
    });
    return () => {
      mqls.forEach((mql) => {
        mql.removeEventListener("change", update);
      });
    };
  }, []);
  return screens;
}
export const Grid = {useBreakpoint};

export {createPortal};
export type {CSSProperties, ReactNode};
