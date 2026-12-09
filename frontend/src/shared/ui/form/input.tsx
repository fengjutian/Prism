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
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import {Floating} from "../internal/Floating";
import type {Option, Size} from "../internal/types";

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
  const locale = useUiLocale();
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
        <button type="button" className="ui-input-clear" aria-label={locale.clear} onClick={clear}>
          <X size={14} />
        </button>
      )}
      {suffix && <span className="ui-input-suffix">{suffix}</span>}
    </span>
  );
}

function PasswordInput(props: InputProps) {
  const [visible, setVisible] = useState(false);
  const locale = useUiLocale();
  return (
    <InputBase
      {...props}
      type={visible ? "text" : "password"}
      suffix={
        <button
          type="button"
          className="ui-input-icon"
          aria-label={visible ? locale.hidePassword : locale.showPassword}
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
  const locale = useUiLocale();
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
        aria-label={locale.search}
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
