import type {ReactNode} from "react";
import {cx} from "../internal/cx";

export function PageHeader({
  title,
  description,
  breadcrumb,
  actions,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  breadcrumb?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cx("ui-page-header", className)}>
      {breadcrumb && <div className="ui-page-breadcrumb">{breadcrumb}</div>}
      <div className="ui-page-header-row">
        <div>
          <h1>{title}</h1>
          {description && <p>{description}</p>}
        </div>
        {actions && <div className="ui-action-bar">{actions}</div>}
      </div>
    </header>
  );
}
export function FilterBar({
  children,
  actions,
  className,
}: {
  children: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("ui-filter-bar", className)}>
      <div className="ui-filter-fields">{children}</div>
      {actions && <div className="ui-action-bar">{actions}</div>}
    </div>
  );
}
export function ActionBar({
  children,
  align = "end",
  sticky,
  className,
}: {
  children: ReactNode;
  align?: "start" | "center" | "end" | "between";
  sticky?: boolean;
  className?: string;
}) {
  return (
    <div className={cx("ui-action-bar", `ui-action-${align}`, sticky && "is-sticky", className)}>
      {children}
    </div>
  );
}
