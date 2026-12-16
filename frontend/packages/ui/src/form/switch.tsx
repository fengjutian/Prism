import {Switch as BaseSwitch} from "@base-ui/react/switch";
import type {ReactNode} from "react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";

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
    <BaseSwitch.Root
      checked={checked}
      disabled={disabled || loading}
      onCheckedChange={onChange}
      className={cx("ui-switch", checked && "is-checked", `ui-switch-${size ?? "middle"}`)}
    >
      <span className="ui-switch-track">
        <BaseSwitch.Thumb className="ui-switch-thumb" />
        {checkedChildren && <span className="ui-switch-label is-on">{checkedChildren}</span>}
        {unCheckedChildren && <span className="ui-switch-label is-off">{unCheckedChildren}</span>}
      </span>
    </BaseSwitch.Root>
  );
}
