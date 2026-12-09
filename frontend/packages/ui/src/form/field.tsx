/** 表单字段容器：label + 控件 + 提示/错误，并把无障碍属性透传给控件。 */
import {cloneElement, isValidElement, useId} from "react";
import type {ReactElement, ReactNode} from "react";
import {cx} from "../internal/cx";

export function Field({
  label,
  extra,
  error,
  required,
  children,
  htmlFor,
  className,
}: {
  label?: ReactNode;
  /** 控件下方的补充说明；有 error 时会被错误信息取代。 */
  extra?: ReactNode;
  error?: ReactNode;
  /** 展示必填星号，并把 `aria-required` 传给控件。 */
  required?: boolean;
  children: ReactNode;
  htmlFor?: string;
  className?: string;
}) {
  const generatedId = useId();
  const controlId = htmlFor ?? `field-${generatedId}`;
  const errorId = `${controlId}-error`;
  const control = isValidElement(children)
    ? cloneElement(children as ReactElement<Record<string, unknown>>, {
        id: controlId,
        "aria-label": typeof label === "string" ? label : undefined,
        "aria-required": required || undefined,
        "aria-invalid": error ? true : undefined,
        "aria-describedby": error ? errorId : undefined,
      })
    : children;
  return (
    <div className={cx("ui-field", Boolean(error) && "is-invalid", className)}>
      {label && (
        <label className="ui-field-label" htmlFor={controlId}>
          {label}
          {required && (
            <span className="ui-field-required" aria-hidden="true">
              *
            </span>
          )}
        </label>
      )}
      {control}
      {extra && !error && <div className="ui-field-extra">{extra}</div>}
      {error && (
        <div className="ui-field-error" id={errorId} role="alert">
          {error}
        </div>
      )}
    </div>
  );
}
