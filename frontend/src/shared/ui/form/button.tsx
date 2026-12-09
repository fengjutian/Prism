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

/** 按钮视觉变体；`type` 与 `variant` 都接受这套值（antd 兼容）。 */
type VisualType = "default" | "primary" | "text" | "link" | "dashed";

export type ButtonProps = Omit<ComponentProps<"button">, "type"> & {
  type?: VisualType | "button" | "submit" | "reset";
  variant?: VisualType;
  htmlType?: "button" | "submit" | "reset";
  danger?: boolean;
  loading?: boolean;
  size?: Size;
  block?: boolean;
  icon?: ReactNode;
};

export function Button({
  type = "button",
  variant,
  htmlType,
  danger,
  loading,
  size = "middle",
  block,
  icon,
  className,
  children,
  disabled,
  ...rest
}: ButtonProps) {
  const visual: VisualType =
    variant ?? (["primary", "text", "link", "dashed"].includes(type) ? (type as VisualType) : "default");
  const nativeType = htmlType ?? (type === "submit" || type === "reset" ? type : "button");
  return (
    <button
      {...rest}
      type={nativeType}
      disabled={disabled || loading}
      className={cx(
        "ui-button",
        `ui-button-${visual}`,
        `ui-button-${size}`,
        danger && "ui-button-danger",
        block && "ui-button-block",
        loading && "is-loading",
        className,
      )}
    >
      {loading ? <LoaderCircle className="ui-spin-icon" size={16} aria-hidden="true" /> : icon}
      {children != null && children !== "" ? <span>{children}</span> : null}
    </button>
  );
}

/* ------------------------------------------------------------------ */
/* Input / Field                                                       */
/* ------------------------------------------------------------------ */
