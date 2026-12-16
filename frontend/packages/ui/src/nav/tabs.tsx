import {Tabs as BaseTabs} from "@base-ui/react/tabs";
import type {ReactNode} from "react";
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
}: {
  items: TabItem[];
  activeKey?: string;
  defaultActiveKey?: string;
  onChange?: (key: string) => void;
  className?: string;
  tabBarExtraContent?: ReactNode;
}) {
  const initial = defaultActiveKey ?? items.find((item) => !item.disabled)?.key ?? items[0]?.key;
  return (
    <BaseTabs.Root
      value={activeKey}
      defaultValue={initial}
      onValueChange={onChange}
      className={cx("ui-tabs", className)}
    >
      <div className="ui-tabs-nav">
        <BaseTabs.List className="ui-tabs-list">
          {items.map((item) => (
            <BaseTabs.Tab
              key={item.key}
              value={item.key}
              disabled={item.disabled}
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
            value={item.key}
            className="ui-tabs-pane"
            keepMounted
          >
            {item.children}
          </BaseTabs.Panel>
        ))}
      </div>
    </BaseTabs.Root>
  );
}
