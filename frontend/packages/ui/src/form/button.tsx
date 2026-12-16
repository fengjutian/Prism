import type {ComponentProps, ReactNode} from "react";
import {LoaderCircle} from "lucide-react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";

/** 按钮视觉变体；`type` 与 `variant` 都接受这套值（antd 兼容）。 */
type VisualType = "default" | "primary" | "text" | "link" | "dashed" | "danger";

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

export function UnstyledButton({className, type = "button", ...props}: ComponentProps<"button">) {
  return <button {...props} type={type} className={cx("ui-unstyled-button", className)} />;
}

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
    variant ??
    (["primary", "text", "link", "dashed", "danger"].includes(type) ? (type as VisualType) : "default");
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
        (danger || visual === "danger") && "ui-button-danger",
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
