import {Popover as BasePopover} from "@base-ui/react/popover";
import {ContextMenu as BaseContextMenu} from "@base-ui/react/context-menu";
import {Search} from "lucide-react";
import {useMemo, useState, type ReactNode} from "react";
import {Input} from "../form/input";
import {cx} from "../internal/cx";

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
};
export function CommandMenu({
  open,
  defaultOpen,
  onOpenChange,
  commands,
  placeholder = "Type a command…",
  emptyText = "No commands found",
  trigger,
  title,
}: CommandMenuProps) {
  const [query, setQuery] = useState("");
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
  const content = (
    <div
      className="ui-command-menu"
      role="dialog"
      aria-label={typeof title === "string" ? title : "Command menu"}
    >
      {title && <div className="ui-command-title">{title}</div>}
      <Input
        autoFocus
        value={query}
        prefix={<Search size={15} />}
        placeholder={placeholder}
        onChange={(event) => setQuery(event.target.value)}
      />
      <div className="ui-command-list" role="listbox">
        {visible.length === 0 ? (
          <div className="ui-command-empty">{emptyText}</div>
        ) : (
          visible.map((item) => (
            <button
              type="button"
              role="option"
              aria-selected="false"
              key={item.key}
              disabled={item.disabled}
              className="ui-command-item"
              onClick={() => {
                item.onSelect?.();
                onOpenChange?.(false);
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
    </div>
  );
  if (!trigger) return open === false ? null : content;
  return (
    <Popover
      trigger={trigger}
      open={open}
      defaultOpen={defaultOpen}
      onOpenChange={onOpenChange}
      className="ui-command-popover"
    >
      {content}
    </Popover>
  );
}
