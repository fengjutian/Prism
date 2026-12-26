import {Switch as BaseSwitch} from "@base-ui/react/switch";
import type {ComponentProps, ReactNode} from "react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";

export type SwitchProps = Omit<
  ComponentProps<typeof BaseSwitch.Root>,
  "checked" | "className" | "onCheckedChange"
> & {
  checked?: boolean;
  className?: string;
  onChange?: (checked: boolean) => void;
  loading?: boolean;
  checkedChildren?: ReactNode;
  unCheckedChildren?: ReactNode;
  size?: Size;
};

export function Switch({
  checked,
  onChange,
  disabled,
  loading,
  checkedChildren,
  unCheckedChildren,
  size,
  className,
  ...rest
}: SwitchProps) {
  return (
    <BaseSwitch.Root
      {...rest}
      checked={checked}
      disabled={disabled || loading}
      onCheckedChange={onChange}
      className={cx("ui-switch", checked && "is-checked", `ui-switch-${size ?? "middle"}`, className)}
    >
      <span className="ui-switch-track">
        <BaseSwitch.Thumb className="ui-switch-thumb" />
        {checkedChildren && <span className="ui-switch-label is-on">{checkedChildren}</span>}
        {unCheckedChildren && <span className="ui-switch-label is-off">{unCheckedChildren}</span>}
      </span>
    </BaseSwitch.Root>
  );
}
