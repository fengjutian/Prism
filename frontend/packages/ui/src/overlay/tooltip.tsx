/** 悬浮提示：优先把事件挂到子元素本身（不额外包一层），必要时才退化用 span 包裹。 */
import {Children, cloneElement, useEffect, useRef, useState} from "react";
import type {ReactElement, ReactNode} from "react";
import {cx} from "../internal/cx";
import {Floating} from "../internal/Floating";

type TriggerProps = {
  className?: string;
  onMouseEnter?: (event: unknown) => void;
  onMouseLeave?: (event: unknown) => void;
  onFocus?: (event: unknown) => void;
  onBlur?: (event: unknown) => void;
  onClick?: (event: unknown) => void;
};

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
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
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

  const bubble = (
    <Floating anchor={anchor} open={open} onClose={hide} className="ui-tooltip">
      {title}
    </Floating>
  );

  // 单个子元素：事件与 ref 直接挂到它身上，DOM 结构不变（迁移 title= 时最安全）。
  const only = Children.count(children) === 1 ? Children.only(children) : null;
  if (only && typeof only === "object" && "props" in (only as ReactElement)) {
    const child = only as ReactElement<Record<string, unknown>>;
    const props = (child.props ?? {}) as TriggerProps & {ref?: unknown};
    const merge = (next: () => void, existing?: (event: unknown) => void) => (event: unknown) => {
      existing?.(event);
      next();
    };
    return (
      <>
        {cloneElement(child, {
          ref: (node: HTMLElement | null) => {
            setAnchor(node);
            const ref = props.ref;
            if (typeof ref === "function") (ref as (instance: HTMLElement | null) => void)(node);
            else if (ref && typeof ref === "object") (ref as {current?: unknown}).current = node;
          },
          className: cx(props.className, className),
          // 提示是纯文本且子元素没有可访问名时，把它作为 aria-label，读屏用户不必悬停也能知道含义。
          "aria-label":
            typeof title === "string" && !(props as {"aria-label"?: string})["aria-label"]
              ? title
              : (props as {"aria-label"?: string})["aria-label"],
          onMouseEnter: byHover ? merge(show, props.onMouseEnter) : props.onMouseEnter,
          onMouseLeave: byHover ? merge(hide, props.onMouseLeave) : props.onMouseLeave,
          onFocus: byFocus ? merge(show, props.onFocus) : props.onFocus,
          onBlur: byFocus ? merge(hide, props.onBlur) : props.onBlur,
          onClick: byClick ? merge(open ? hide : show, props.onClick) : props.onClick,
        } as Record<string, unknown>)}
        {bubble}
      </>
    );
  }

  // 多个子节点 / 纯文本：退化为包裹一层（旧行为）。
  return (
    <span
      ref={setAnchor}
      className={cx("ui-tooltip-anchor", className)}
      onMouseEnter={byHover ? show : undefined}
      onMouseLeave={byHover ? hide : undefined}
      onFocus={byFocus ? show : undefined}
      onBlur={byFocus ? hide : undefined}
      onClick={byClick ? () => (open ? hide() : show()) : undefined}
    >
      {children}
      {bubble}
    </span>
  );
}
