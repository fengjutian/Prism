import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Select as BaseSelect} from "@base-ui/react/select";
import {Check, ChevronDown, X} from "lucide-react";
import type {ComponentProps, ReactNode} from "react";
import "./controls.css";
import {useUiLocale} from "./internal/locale";

export function Button({
  variant = "default",
  className = "",
  type = "button",
  ...props
}: ComponentProps<"button"> & {variant?: "default" | "primary" | "link" | "danger"}) {
  return <button {...props} type={type} className={`ctl-button ctl-button-${variant} ${className}`} />;
}

export function Input(props: ComponentProps<"input">) {
  return <input {...props} className={`ctl-input ${props.className ?? ""}`} />;
}

export function Select({
  value,
  onChange,
  options,
  label,
  placeholder,
  disabled,
  popupClassName,
}: {
  value: string;
  onChange: (value: string) => void;
  options: {value: string; label: string}[];
  label: string;
  placeholder?: string;
  disabled?: boolean;
  popupClassName?: string;
}) {
  return (
    <BaseSelect.Root
      value={value}
      items={options}
      disabled={disabled}
      onValueChange={(next) => onChange(next ?? "")}
    >
      <BaseSelect.Trigger className="ctl-select-trigger" aria-label={label}>
        <BaseSelect.Value>
          {options.find((item) => item.value === value)?.label ?? placeholder}
        </BaseSelect.Value>
        <BaseSelect.Icon>
          <ChevronDown size={16} aria-hidden="true" />
        </BaseSelect.Icon>
      </BaseSelect.Trigger>
      <BaseSelect.Portal>
        <BaseSelect.Positioner className="ctl-select-positioner" sideOffset={6} alignItemWithTrigger={false}>
          <BaseSelect.Popup className={`ctl-select-popup ${popupClassName ?? ""}`}>
            <BaseSelect.List>
              {options.map((item) => (
                <BaseSelect.Item className="ctl-select-item" key={item.value} value={item.value}>
                  <BaseSelect.ItemText>{item.label}</BaseSelect.ItemText>
                  <BaseSelect.ItemIndicator>
                    <Check size={16} aria-hidden="true" />
                  </BaseSelect.ItemIndicator>
                </BaseSelect.Item>
              ))}
            </BaseSelect.List>
          </BaseSelect.Popup>
        </BaseSelect.Positioner>
      </BaseSelect.Portal>
    </BaseSelect.Root>
  );
}

export function Table(props: ComponentProps<"table">) {
  return (
    <div className="ctl-table-scroll">
      <table {...props} className="ctl-table" />
    </div>
  );
}

export function Dialog({
  open,
  onOpenChange,
  title,
  children,
  wide = false,
  closeLabel,
  closeDisabled = false,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: ReactNode;
  wide?: boolean;
  closeLabel?: string;
  closeDisabled?: boolean;
}) {
  const locale = useUiLocale();
  return (
    <BaseDialog.Root open={open} onOpenChange={onOpenChange}>
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="ctl-dialog-backdrop" />
        <BaseDialog.Popup className={wide ? "ctl-dialog-popup ctl-dialog-popup-wide" : "ctl-dialog-popup"}>
          <header className="ctl-dialog-header">
            <BaseDialog.Title>{title}</BaseDialog.Title>
            <BaseDialog.Close
              type="button"
              className="ctl-dialog-close"
              aria-label={closeLabel ?? locale.close}
              disabled={closeDisabled}
            >
              <X size={18} aria-hidden="true" />
            </BaseDialog.Close>
          </header>
          {children}
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
