import {Tooltip as BaseTooltip} from "@base-ui/react/tooltip";
import type {ReactNode} from "react";
import {cx} from "../internal/cx";

export function Tooltip({
  title,
  children,
  className,
  openDelay = 300,
}: {
  title?: ReactNode;
  children: ReactNode;
  className?: string;
  trigger?: string | string[];
  openDelay?: number;
}) {
  if (title == null || title === "") return <>{children}</>;
  return (
    <BaseTooltip.Provider delay={openDelay}>
      <BaseTooltip.Root>
        <BaseTooltip.Trigger render={<span className="ui-tooltip-anchor" />}>{children}</BaseTooltip.Trigger>
        <BaseTooltip.Portal>
          <BaseTooltip.Positioner sideOffset={6}>
            <BaseTooltip.Popup className={cx("ui-tooltip", className)}>{title}</BaseTooltip.Popup>
          </BaseTooltip.Positioner>
        </BaseTooltip.Portal>
      </BaseTooltip.Root>
    </BaseTooltip.Provider>
  );
}
