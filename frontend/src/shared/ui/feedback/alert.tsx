import type {CSSProperties, ReactNode} from "react";
import {Check, Info, TriangleAlert, X} from "lucide-react";
import {cx} from "../internal/cx";

export function Alert({
  type = "info",
  showIcon,
  message,
  description,
  action,
  style,
  className,
}: {
  type?: "success" | "info" | "warning" | "error";
  showIcon?: boolean;
  message?: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  style?: CSSProperties;
  className?: string;
}) {
  return (
    <div className={cx("ui-alert", `ui-alert-${type}`, className)} style={style} role="alert">
      {showIcon && (
        <span className="ui-alert-icon" aria-hidden="true">
          {type === "success" ? (
            <Check size={16} />
          ) : type === "warning" ? (
            <TriangleAlert size={16} />
          ) : type === "error" ? (
            <X size={16} />
          ) : (
            <Info size={16} />
          )}
        </span>
      )}
      <div className="ui-alert-body">
        {message && <div className="ui-alert-message">{message}</div>}
        {description && <div className="ui-alert-description">{description}</div>}
        {action && <div className="ui-alert-action">{action}</div>}
      </div>
    </div>
  );
}
