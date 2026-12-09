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

export function Collapse({
  items = [],
  defaultActiveKey,
  className,
}: {
  items: {key: string; label: ReactNode; children: ReactNode}[];
  defaultActiveKey?: string | string[];
  className?: string;
}) {
  const initial =
    defaultActiveKey == null ? [] : Array.isArray(defaultActiveKey) ? defaultActiveKey : [defaultActiveKey];
  const [open, setOpen] = useState<string[]>(initial);
  return (
    <div className={cx("ui-collapse", className)}>
      {items.map((item) => (
        <section key={item.key} className="ui-collapse-item">
          <button
            type="button"
            className="ui-collapse-header"
            aria-expanded={open.includes(item.key)}
            onClick={() =>
              setOpen((keys) =>
                keys.includes(item.key) ? keys.filter((key) => key !== item.key) : [...keys, item.key],
              )
            }
          >
            {item.label}
            <ChevronDown size={16} className="ui-collapse-arrow" />
          </button>
          {open.includes(item.key) && <div className="ui-collapse-body">{item.children}</div>}
        </section>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Overlays                                                            */
/* ------------------------------------------------------------------ */
