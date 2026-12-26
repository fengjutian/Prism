import {Tabs as BaseTabs} from "@base-ui/react/tabs";
import {useEffect, useState, type ReactNode} from "react";
import {cx} from "../internal/cx";

export type TabItem = {
  key: string;
  label?: ReactNode;
  icon?: ReactNode;
  children?: ReactNode;
  disabled?: boolean;
};
export function Tabs({
  items,
  activeKey,
  defaultActiveKey,
  onChange,
  className,
  tabBarExtraContent,
  size = "middle",
  lazy = false,
}: {
  items: TabItem[];
  activeKey?: string;
  defaultActiveKey?: string;
  onChange?: (key: string) => void;
  className?: string;
  tabBarExtraContent?: ReactNode;
  /** `small` compacts the tab bar for nested or drawer surfaces. */
  size?: "small" | "middle";
  /** Mount a panel only after it is first activated, then keep its state. */
  lazy?: boolean;
}) {
  const initial = defaultActiveKey ?? items.find((item) => !item.disabled)?.key ?? items[0]?.key;
  const [current, setCurrent] = useState(initial);
  const value = activeKey ?? current ?? initial;
  const [visited, setVisited] = useState<Set<string>>(() => new Set(activeKey ?? (initial ? [initial] : [])));
  useEffect(() => {
    if (!activeKey) return;
    setVisited((previous) => (previous.has(activeKey) ? previous : new Set(previous).add(activeKey)));
  }, [activeKey]);
  function select(key: string) {
    if (activeKey === undefined) setCurrent(key);
    setVisited((previous) => (previous.has(key) ? previous : new Set(previous).add(key)));
    onChange?.(key);
  }
  return (
    <BaseTabs.Root
      value={value}
      defaultValue={initial}
      onValueChange={(next) => select(String(next))}
      className={cx("ui-tabs", size === "small" && "ui-tabs-small", className)}
    >
      <div className="ui-tabs-nav">
        <BaseTabs.List className="ui-tabs-list">
          {items.map((item) => (
            <BaseTabs.Tab
              key={item.key}
              value={item.key}
              disabled={item.disabled}
              aria-controls={`panel-${item.key}`}
              render={<button type="button" id={`tab-${item.key}`} disabled={item.disabled} />}
              className="ui-tabs-tab"
            >
              {item.icon}
              {item.label}
            </BaseTabs.Tab>
          ))}
        </BaseTabs.List>
        {tabBarExtraContent && <div className="ui-tabs-extra">{tabBarExtraContent}</div>}
      </div>
      <div className="ui-tabs-content">
        {items.map((item) => (
          <BaseTabs.Panel
            key={item.key}
            id={`panel-${item.key}`}
            aria-labelledby={`tab-${item.key}`}
            value={item.key}
            className="ui-tabs-pane"
            keepMounted
          >
            {!lazy || item.key === value || visited.has(item.key) ? item.children : null}
          </BaseTabs.Panel>
        ))}
      </div>
    </BaseTabs.Root>
  );
}
