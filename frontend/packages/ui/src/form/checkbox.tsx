import type {ChangeEvent, ReactNode} from "react";
import {cx} from "../internal/cx";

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
