/** 从 kit.tsx 拆出的表单分组：对外仍由 `@ui/kit` 统一导出。 */
import {cloneElement, isValidElement, useId} from "react";
import type {ReactElement, ReactNode} from "react";
import {cx} from "../internal/cx";

export function Field({
  label,
  extra,
  error,
  children,
  htmlFor,
  className,
}: {
  label?: ReactNode;
  extra?: ReactNode;
  error?: ReactNode;
  children: ReactNode;
  htmlFor?: string;
  className?: string;
}) {
  const generatedId = useId();
  const controlId = htmlFor ?? `field-${generatedId}`;
  const control = isValidElement(children)
    ? cloneElement(children as ReactElement<Record<string, unknown>>, {
        id: controlId,
        "aria-label": typeof label === "string" ? label : undefined,
      })
    : children;
  return (
    <div className={cx("ui-field", className)}>
      {label && (
        <label className="ui-field-label" htmlFor={controlId}>
          {label}
        </label>
      )}
      {control}
      {extra && !error && <div className="ui-field-extra">{extra}</div>}
      {error && (
        <div className="ui-field-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Select                                                              */
/* ------------------------------------------------------------------ */
