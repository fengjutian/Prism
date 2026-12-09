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

export function Checkbox({
  checked,
  onChange,
  disabled,
  children,
  className,
}: {
  checked?: boolean;
  onChange?: (event: ChangeEvent<HTMLInputElement>) => void;
  disabled?: boolean;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <label className={cx("ui-checkbox", disabled && "is-disabled", className)}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={onChange} />
      <span>{children}</span>
    </label>
  );
}
