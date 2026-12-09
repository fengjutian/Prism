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
  const first = activeKey ?? defaultActiveKey ?? items.find((item) => !item.disabled)?.key ?? items[0]?.key;
  const [inner, setInner] = useState<string | undefined>(first);
  const current = activeKey ?? inner;
  const active = items.find((item) => item.key === current && !item.disabled) ?? items[0];
  return (
    <div className={cx("ui-tabs", className)}>
      <div className="ui-tabs-nav" role="tablist">
        <div className="ui-tabs-list">
          {items.map((item) => (
            <button
              type="button"
              key={item.key}
              role="tab"
              id={`tab-${item.key}`}
              aria-selected={item.key === active?.key}
              aria-controls={`panel-${item.key}`}
              disabled={item.disabled}
              className={cx("ui-tabs-tab", item.key === active?.key && "is-active")}
              onClick={() => {
                if (activeKey === undefined) setInner(item.key);
                onChange?.(item.key);
              }}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
        </div>
        {tabBarExtraContent && <div className="ui-tabs-extra">{tabBarExtraContent}</div>}
      </div>
      <div className="ui-tabs-content">
        {items.map((item) => (
          <div
            key={item.key}
            className="ui-tabs-pane"
            role="tabpanel"
            id={`panel-${item.key}`}
            aria-labelledby={`tab-${item.key}`}
            hidden={item.key !== active?.key}
          >
            {item.children}
          </div>
        ))}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Collapse                                                            */
/* ------------------------------------------------------------------ */
