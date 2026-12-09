/** 从 kit.tsx 拆出的表单分组：对外仍由 `@ui/kit` 统一导出。 */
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
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Combobox} from "@base-ui/react/combobox";
import {Check, ChevronDown, Eye, EyeOff, Info, LoaderCircle, Search, TriangleAlert, X} from "lucide-react";
import {cx} from "../internal/cx";
import {Floating} from "../internal/Floating";
import type {Option, Size} from "../internal/types";

export function Switch({
  checked,
  onChange,
  disabled,
  loading,
  checkedChildren,
  unCheckedChildren,
  size,
}: {
  checked?: boolean;
  onChange?: (checked: boolean) => void;
  disabled?: boolean;
  loading?: boolean;
  checkedChildren?: ReactNode;
  unCheckedChildren?: ReactNode;
  size?: Size;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={!!checked}
      disabled={disabled || loading}
      className={cx("ui-switch", checked && "is-checked", `ui-switch-${size ?? "middle"}`)}
      onClick={() => onChange?.(!checked)}
    >
      <span className="ui-switch-track">
        <span className="ui-switch-thumb" />
        {checkedChildren && <span className="ui-switch-label is-on">{checkedChildren}</span>}
        {unCheckedChildren && <span className="ui-switch-label is-off">{unCheckedChildren}</span>}
      </span>
    </button>
  );
}
