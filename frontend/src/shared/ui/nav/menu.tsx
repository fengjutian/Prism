/** 从 kit.tsx 拆出的分组模块：对外仍由 `@ui/kit` 统一导出。 */
import {
  Children,
  cloneElement,
  isValidElement,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type {CSSProperties, ChangeEvent, ComponentProps, ReactElement, ReactNode} from "react";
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
            <li key={item.key} className={cx("ui-menu-group", open && "is-open")}>
              <button
                type="button"
                className="ui-menu-group-title"
                aria-expanded={open}
                onClick={() =>
                  onOpenChange?.(open ? openKeys.filter((key) => key !== item.key) : [...openKeys, item.key])
                }
              >
                <span>{item.label}</span>
                <ChevronDown size={15} className="ui-menu-chevron" />
              </button>
              {open && (
                <ul className="ui-menu-sub">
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
                </ul>
              )}
            </li>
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
