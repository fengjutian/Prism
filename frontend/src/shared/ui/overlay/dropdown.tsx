/** 从 kit.tsx 拆出的浮层分组：对外仍由 `@ui/kit` 统一导出。 */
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
import {createPortal} from "react-dom";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Check, ChevronDown, X} from "lucide-react";
import {Button} from "../form/button";
import {cx} from "../internal/cx";
import {Floating} from "../internal/Floating";

export function Dropdown({
  children,
  menu,
}: {
  children: ReactNode;
  menu: {items: {key: string; label: ReactNode}[]; onClick?: ({key}: {key: string}) => void};
}) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  return (
    <span ref={anchorRef} className="ui-dropdown-anchor" onClick={() => setOpen((next) => !next)}>
      {children}
      <Floating anchor={anchorRef.current} open={open} onClose={() => setOpen(false)} className="ui-dropdown">
        {menu.items.map((item) => (
          <button
            type="button"
            key={item.key}
            className="ui-dropdown-item"
            onClick={() => {
              menu.onClick?.({key: item.key});
              setOpen(false);
            }}
          >
            {item.label}
          </button>
        ))}
      </Floating>
    </span>
  );
}
