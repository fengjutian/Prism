/** 悬浮提示：hover / focus / click 触发，默认 300ms 延迟避免扫过时闪烁。 */
import {useEffect, useRef, useState} from "react";
import type {ReactNode} from "react";
import {cx} from "../internal/cx";
import {Floating} from "../internal/Floating";

export function Tooltip({
  title,
  children,
  className,
  trigger,
  openDelay = 300,
}: {
  title?: ReactNode;
  children: ReactNode;
  className?: string;
  /** 触发方式，默认 ["hover", "focus"]；可加 "click"。 */
  trigger?: string | string[];
  /** 打开延迟（ms），默认 300；传 0 立即打开。 */
  openDelay?: number;
}) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current != null) window.clearTimeout(timer.current);
    },
    [],
  );

  if (title == null) return <>{children}</>;

  const triggers = Array.isArray(trigger) ? trigger : trigger ? [trigger] : ["hover", "focus"];
  const byHover = triggers.includes("hover");
  const byFocus = triggers.includes("focus");
  const byClick = triggers.includes("click");

  const show = () => {
    if (openDelay <= 0) {
      setOpen(true);
      return;
    }
    if (timer.current != null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setOpen(true), openDelay);
  };

  const hide = () => {
    if (timer.current != null) window.clearTimeout(timer.current);
    setOpen(false);
  };

  return (
    <span
      ref={anchorRef}
      className={cx("ui-tooltip-anchor", className)}
      onMouseEnter={byHover ? show : undefined}
      onMouseLeave={byHover ? hide : undefined}
      onFocus={byFocus ? show : undefined}
      onBlur={byFocus ? hide : undefined}
      onClick={byClick ? () => (open ? hide() : show()) : undefined}
    >
      {children}
      <Floating anchor={anchorRef.current} open={open} onClose={hide} className="ui-tooltip">
        {title}
      </Floating>
    </span>
  );
}
