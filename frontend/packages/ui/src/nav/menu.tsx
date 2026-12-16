import type {ReactNode} from "react";
import {Collapsible as BaseCollapsible} from "@base-ui/react/collapsible";
import {cx} from "../internal/cx";
import {ChevronDown} from "lucide-react";

export type MenuItem = {key: string; label: ReactNode; icon?: ReactNode; children?: MenuItem[]};
export function Menu({
  items,
  selectedKeys = [],
  openKeys = [],
  onOpenChange,
  onClick,
  className,
}: {
  items: MenuItem[];
  selectedKeys?: string[];
  openKeys?: string[];
  onOpenChange?: (keys: string[]) => void;
  onClick?: ({key}: {key: string}) => void;
  className?: string;
}) {
  return (
    <ul className={cx("ui-menu", className)} role="menu">
      {items.map((item) => {
        if (item.children) {
          const open = openKeys.includes(item.key);
          return (
            <BaseCollapsible.Root
              key={item.key}
              open={open}
              onOpenChange={(next) =>
                onOpenChange?.(next ? [...openKeys, item.key] : openKeys.filter((key) => key !== item.key))
              }
              render={<li className={cx("ui-menu-group", open && "is-open")} />}
            >
              <BaseCollapsible.Trigger type="button" className="ui-menu-group-title">
                <span>{item.label}</span>
                <ChevronDown size={15} className="ui-menu-chevron" />
              </BaseCollapsible.Trigger>
              <BaseCollapsible.Panel render={<ul className="ui-menu-sub" />}>
                {item.children.map((child) => (
                  <li key={child.key}>
                    <button
                      type="button"
                      role="menuitem"
                      className={cx("ui-menu-item", selectedKeys.includes(child.key) && "is-selected")}
                      onClick={() => onClick?.({key: child.key})}
                    >
                      {child.icon}
                      <span>{child.label}</span>
                    </button>
                  </li>
                ))}
              </BaseCollapsible.Panel>
            </BaseCollapsible.Root>
          );
        }
        return (
          <li key={item.key}>
            <button
              type="button"
              role="menuitem"
              className={cx("ui-menu-item", selectedKeys.includes(item.key) && "is-selected")}
              onClick={() => onClick?.({key: item.key})}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/* ------------------------------------------------------------------ */
/* App / message / Grid                                                */
/* ------------------------------------------------------------------ */
