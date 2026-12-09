/** 从 kit.tsx 拆出的表单分组：对外仍由 `@ui/kit` 统一导出。 */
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
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Combobox} from "@base-ui/react/combobox";
import {Check, ChevronDown, Eye, EyeOff, Info, LoaderCircle, Search, TriangleAlert, X} from "lucide-react";
import {createPortal} from "react-dom";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import {Floating} from "../internal/Floating";
import type {Option, Size} from "../internal/types";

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
  placeholder,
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
  const locale = useUiLocale();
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
      <span className="ui-select-placeholder">{placeholder ?? locale.selectPlaceholder}</span>
    ) : multiple ? (
      <span className="ui-select-tags">
        {selectedLabels.map((item) => (
          <span className="ui-select-tag" key={item.value}>
            {item.label}
            <span
              className="ui-select-tag-x"
              role="button"
              aria-label={locale.removeOption(String(item.label))}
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
              aria-label={locale.clear}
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
            {options.length === 0 && <div className="ui-select-empty">{locale.emptyOptions}</div>}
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
