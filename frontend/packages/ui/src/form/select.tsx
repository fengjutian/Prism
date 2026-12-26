import {Select as BaseSelect} from "@base-ui/react/select";
import {Check, ChevronDown, LoaderCircle, X} from "lucide-react";
import type {CSSProperties} from "react";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import type {Option, Size} from "../internal/types";

export type SelectProps = {
  value?: string | number | (string | number)[];
  onChange?: (value: any) => void;
  options?: Option[];
  items?: Option[];
  placeholder?: string;
  disabled?: boolean;
  allowClear?: boolean;
  mode?: "multiple";
  style?: CSSProperties;
  className?: string;
  popupClassName?: string;
  size?: Size;
  loading?: boolean;
  id?: string;
  name?: string;
  form?: string;
  required?: boolean;
  label?: string;
  onValueChange?: (value: any) => void;
  "aria-label"?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean | "true" | "false";
  "data-testid"?: string;
  optionFilterProp?: string;
};

export function Select({
  value,
  onChange,
  options: optionsProp,
  items: itemsProp,
  placeholder,
  disabled,
  allowClear,
  mode,
  style,
  className,
  popupClassName,
  size = "small",
  loading,
  id,
  name,
  form,
  required,
  label,
  onValueChange,
  "aria-label": ariaLabel,
  "aria-describedby": ariaDescribedBy,
  "aria-invalid": ariaInvalid,
  "data-testid": testId,
}: SelectProps) {
  const options = optionsProp ?? itemsProp ?? [];
  const locale = useUiLocale();
  const multiple = mode === "multiple";
  const items = options.map((option) => ({...option, value: String(option.value)}));
  const selected = multiple
    ? (Array.isArray(value) ? value : []).map(String)
    : value == null
      ? null
      : String(value);
  const hasSelection = Array.isArray(selected) ? selected.length > 0 : selected !== null && selected !== "";
  const emitChange = (next: any) => {
    onChange?.(next);
    onValueChange?.(next);
  };
  const clear = () => emitChange(multiple ? [] : undefined);
  return (
    <span className={cx("ui-select", className)} style={style} role="group" aria-label={ariaLabel ?? label}>
      <BaseSelect.Root
        items={items}
        value={selected as any}
        name={name}
        form={form}
        required={required}
        multiple={multiple}
        disabled={disabled || loading}
        onValueChange={(next) => {
          if (multiple)
            emitChange(
              (next as string[]).map(
                (item) => options.find((option) => String(option.value) === item)?.value ?? item,
              ),
            );
          else emitChange(options.find((option) => String(option.value) === next)?.value ?? next);
        }}
      >
        <BaseSelect.Trigger
          id={id}
          className={cx("ui-select-trigger", `ui-select-${size}`)}
          aria-label={ariaLabel ?? label}
          aria-describedby={ariaDescribedBy}
          aria-invalid={ariaInvalid}
          data-testid={testId}
        >
          <BaseSelect.Value className="ui-select-value" placeholder={placeholder}>
            {(selectedValue) => {
              const values = Array.isArray(selectedValue) ? selectedValue : [selectedValue];
              const text = values
                .filter((item) => item != null)
                .map((item) => items.find((option) => option.value === item)?.label ?? String(item))
                .join(", ");
              return text || placeholder;
            }}
          </BaseSelect.Value>
          {loading ? (
            <LoaderCircle className="ui-spin-icon" size={14} />
          ) : (
            <BaseSelect.Icon className="ui-select-icon">
              <ChevronDown size={14} />
            </BaseSelect.Icon>
          )}
        </BaseSelect.Trigger>
        {allowClear && hasSelection && (
          <button type="button" className="ui-select-clear" aria-label={locale.clear} onClick={clear}>
            <X size={13} />
          </button>
        )}
        <BaseSelect.Portal>
          <BaseSelect.Positioner
            className="ui-select-positioner"
            sideOffset={4}
            align="start"
            alignItemWithTrigger={false}
          >
            <BaseSelect.Popup className={cx("ui-select-popup", popupClassName)}>
              <BaseSelect.List>
                {items.map((item) => (
                  <BaseSelect.Item
                    className="ui-select-option"
                    key={item.value}
                    value={item.value}
                    disabled={item.disabled}
                  >
                    <BaseSelect.ItemText>{item.label}</BaseSelect.ItemText>
                    <BaseSelect.ItemIndicator>
                      <Check size={14} />
                    </BaseSelect.ItemIndicator>
                  </BaseSelect.Item>
                ))}
              </BaseSelect.List>
            </BaseSelect.Popup>
          </BaseSelect.Positioner>
        </BaseSelect.Portal>
      </BaseSelect.Root>
    </span>
  );
}
