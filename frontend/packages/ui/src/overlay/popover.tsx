import {Popover as BasePopover} from "@base-ui/react/popover";
import {ContextMenu as BaseContextMenu} from "@base-ui/react/context-menu";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Search} from "lucide-react";
import {useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode} from "react";
import {Input} from "../form/input";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";

/** Low-level composition API for advanced surfaces that cannot use the convenience Popover wrapper. */
export const PopoverPrimitive = BasePopover;

export type PopoverProps = {
  trigger: ReactNode;
  children: ReactNode;
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  placement?: "top" | "bottom" | "left" | "right";
  className?: string;
};
export function Popover({
  trigger,
  children,
  open,
  defaultOpen,
  onOpenChange,
  placement = "bottom",
  className,
}: PopoverProps) {
  return (
    <BasePopover.Root open={open} defaultOpen={defaultOpen} onOpenChange={onOpenChange}>
      <BasePopover.Trigger render={<span className="ui-popover-trigger" />}>{trigger}</BasePopover.Trigger>
      <BasePopover.Portal>
        <BasePopover.Positioner side={placement} sideOffset={6}>
          <BasePopover.Popup className={cx("ui-popover", className)}>{children}</BasePopover.Popup>
        </BasePopover.Positioner>
      </BasePopover.Portal>
    </BasePopover.Root>
  );
}

export type MenuCommand = {
  key: string;
  label: ReactNode;
  description?: ReactNode;
  icon?: ReactNode;
  keywords?: string[];
  disabled?: boolean;
  shortcut?: ReactNode;
  onSelect?: () => void;
};
export function ContextMenu({children, items}: {children: ReactNode; items: MenuCommand[]}) {
  return (
    <BaseContextMenu.Root>
      <BaseContextMenu.Trigger render={<span className="ui-context-trigger" />}>
        {children}
      </BaseContextMenu.Trigger>
      <BaseContextMenu.Portal>
        <BaseContextMenu.Positioner>
          <BaseContextMenu.Popup className="ui-context-menu">
            {items.map((item) => (
              <BaseContextMenu.Item
                key={item.key}
                disabled={item.disabled}
                className="ui-command-item"
                onClick={item.onSelect}
              >
                {item.icon}
                <span className="ui-command-copy">
                  <strong>{item.label}</strong>
                  {item.description && <small>{item.description}</small>}
                </span>
                {item.shortcut && <kbd>{item.shortcut}</kbd>}
              </BaseContextMenu.Item>
            ))}
          </BaseContextMenu.Popup>
        </BaseContextMenu.Positioner>
      </BaseContextMenu.Portal>
    </BaseContextMenu.Root>
  );
}

export type CommandMenuProps = {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  commands: MenuCommand[];
  placeholder?: string;
  emptyText?: ReactNode;
  trigger?: ReactNode;
  title?: ReactNode;
  shortcut?: string;
};
export function CommandMenu({
  open,
  defaultOpen,
  onOpenChange,
  commands,
  placeholder,
  emptyText,
  trigger,
  title,
  shortcut,
}: CommandMenuProps) {
  const locale = useUiLocale();
  const [internalOpen, setInternalOpen] = useState(defaultOpen ?? !trigger);
  const actualOpen = open ?? internalOpen;
  const changeOpen = useCallback(
    (next: boolean) => {
      if (open === undefined) setInternalOpen(next);
      onOpenChange?.(next);
    },
    [open, onOpenChange],
  );
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return needle
      ? commands.filter((item) =>
          [item.key, typeof item.label === "string" ? item.label : "", ...(item.keywords ?? [])]
            .join(" ")
            .toLowerCase()
            .includes(needle),
        )
      : commands;
  }, [commands, query]);
  useEffect(() => {
    if (!shortcut) return;
    const listener = (event: globalThis.KeyboardEvent) => {
      const keys = shortcut.toLowerCase().split("+");
      const matches = keys.every((key) =>
        key === "mod"
          ? event.ctrlKey || event.metaKey
          : key === "shift"
            ? event.shiftKey
            : key === "alt"
              ? event.altKey
              : event.key.toLowerCase() === key,
      );
      if (matches) {
        event.preventDefault();
        changeOpen(!actualOpen);
      }
    };
    addEventListener("keydown", listener);
    return () => removeEventListener("keydown", listener);
  }, [shortcut, actualOpen, changeOpen]);
  const keydown = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      let next = active;
      do next = (next + direction + visible.length) % visible.length;
      while (visible[next]?.disabled && next !== active);
      setActive(next);
      itemRefs.current[next]?.focus();
    }
    if (event.key === "Home") {
      event.preventDefault();
      setActive(0);
      itemRefs.current[0]?.focus();
    }
    if (event.key === "End") {
      event.preventDefault();
      const next = visible.length - 1;
      setActive(next);
      itemRefs.current[next]?.focus();
    }
    if (event.key === "Escape") changeOpen(false);
  };
  // 菜单内容。拆成两段渲染而不是让 role 变成动态表达式：
  // 静态 role 才能让 biome 判定 ARIA 属性是否被该 role 支持，
  // 动态 role 会被判成「未知 role 不支持 aria-label」。
  //
  // `group` 这个 role 不支持 aria-label（assistive tech 会忽略或误报）。
  // 嵌在弹窗里时，外层 BaseDialog.Popup 已经带上了名字（title 或
  // "Command menu"），这里再标一次既冗余又会被读屏重复播报，
  // 所以只有独立的 dialog 形态才命名。
  const menu = (dialog: boolean) => (
    <>
      {title &&
        (dialog ? (
          <BaseDialog.Title className="ui-command-title">{title}</BaseDialog.Title>
        ) : (
          <div className="ui-command-title">{title}</div>
        ))}
      <Input
        autoFocus
        value={query}
        prefix={<Search size={15} />}
        placeholder={placeholder ?? locale.commandPlaceholder}
        onChange={(event) => {
          setQuery(event.target.value);
          setActive(0);
        }}
      />
      <div className="ui-command-list" role="listbox">
        {visible.length === 0 ? (
          <div className="ui-command-empty">{emptyText ?? locale.commandEmpty}</div>
        ) : (
          visible.map((item, index) => (
            <button
              type="button"
              role="option"
              aria-selected="false"
              tabIndex={index === active ? 0 : -1}
              ref={(node) => {
                itemRefs.current[index] = node;
              }}
              key={item.key}
              disabled={item.disabled}
              className="ui-command-item"
              onClick={() => {
                item.onSelect?.();
                changeOpen(false);
              }}
            >
              {item.icon}
              <span className="ui-command-copy">
                <strong>{item.label}</strong>
                {item.description && <small>{item.description}</small>}
              </span>
              {item.shortcut && <kbd>{item.shortcut}</kbd>}
            </button>
          ))
        )}
      </div>
    </>
  );
  const content = (dialog = false) =>
    dialog ? (
      <div className="ui-command-menu" role="group" onKeyDown={keydown}>
        {menu(true)}
      </div>
    ) : (
      <div
        className="ui-command-menu"
        role="dialog"
        aria-label={typeof title === "string" ? title : "Command menu"}
        onKeyDown={keydown}
      >
        {menu(false)}
      </div>
    );
  if (!trigger)
    return (
      <BaseDialog.Root open={actualOpen} onOpenChange={changeOpen}>
        <BaseDialog.Portal>
          <BaseDialog.Backdrop className="ui-command-backdrop" />
          <BaseDialog.Popup className="ui-command-dialog" aria-label={!title ? "Command menu" : undefined}>
            {content(true)}
          </BaseDialog.Popup>
        </BaseDialog.Portal>
      </BaseDialog.Root>
    );
  return (
    <Popover trigger={trigger} open={actualOpen} onOpenChange={changeOpen} className="ui-command-popover">
      {content()}
    </Popover>
  );
}
