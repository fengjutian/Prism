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
  const locale = useUiLocale();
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
          <Combobox.Trigger className="ui-autocomplete-trigger" aria-label={locale.expandOptions}>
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
