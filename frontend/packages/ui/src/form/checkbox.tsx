import {Checkbox as BaseCheckbox} from "@base-ui/react/checkbox";
import {Check} from "lucide-react";
import type {ReactNode} from "react";
import {cx} from "../internal/cx";

export function Checkbox({
  checked,
  onChange,
  onCheckedChange,
  disabled,
  children,
  className,
}: {
  checked?: boolean;
  onChange?: (event: {target: {checked: boolean}}) => void;
  onCheckedChange?: (checked: boolean) => void;
  disabled?: boolean;
  children?: ReactNode;
  className?: string;
}) {
  return (
    // Base UI renders the associated hidden checkbox input inside Root at runtime.
    // biome-ignore lint/a11y/noLabelWithoutControl: association is supplied by Base UI.
    <label className={cx("ui-checkbox", disabled && "is-disabled", className)}>
      <BaseCheckbox.Root
        checked={checked}
        disabled={disabled}
        onCheckedChange={(next) => {
          onChange?.({target: {checked: next}});
          onCheckedChange?.(next);
        }}
      >
        <BaseCheckbox.Indicator>
          <Check size={12} />
        </BaseCheckbox.Indicator>
      </BaseCheckbox.Root>
      {children != null ? <span>{children}</span> : null}
    </label>
  );
}
