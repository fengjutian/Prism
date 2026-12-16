import {Tooltip as BaseTooltip} from "@base-ui/react/tooltip";
import {isValidElement, type ReactNode, useEffect, useRef, useState} from "react";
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
  const childElement = isValidElement(children) ? children : null;
  const accessibleLabel =
    childElement && typeof childElement.props === "object" && childElement.props !== null
      ? ((childElement.props as {"aria-label"?: string})["aria-label"] ??
        (typeof title === "string" ? title : undefined))
      : typeof title === "string"
        ? title
        : undefined;
  const [open, setOpen] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearTimer = () => {
    if (timer.current != null) clearTimeout(timer.current);
    timer.current = null;
  };
  useEffect(
    () => () => {
      if (timer.current != null) clearTimeout(timer.current);
    },
    [],
  );
  const show = () => {
    clearTimer();
    if (openDelay <= 0) setOpen(true);
    else timer.current = setTimeout(() => setOpen(true), openDelay);
  };
  const hide = () => {
    clearTimer();
    setOpen(false);
  };
  if (title == null || title === "") return <>{children}</>;
  return (
    <BaseTooltip.Provider delay={openDelay}>
      <BaseTooltip.Root open={open} onOpenChange={setOpen}>
        <BaseTooltip.Trigger
          render={childElement ?? <span className="ui-tooltip-anchor" />}
          aria-label={accessibleLabel}
          onMouseEnter={show}
          onMouseLeave={hide}
        >
          {childElement ? undefined : children}
        </BaseTooltip.Trigger>
        <BaseTooltip.Portal>
          <BaseTooltip.Positioner sideOffset={6}>
            <BaseTooltip.Popup className={cx("ui-tooltip", className)}>{title}</BaseTooltip.Popup>
          </BaseTooltip.Positioner>
        </BaseTooltip.Portal>
      </BaseTooltip.Root>
    </BaseTooltip.Provider>
  );
}
