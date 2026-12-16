import type {DetailsHTMLAttributes, HTMLAttributes} from "react";
import {cx} from "../internal/cx";

export function Disclosure({className, ...props}: DetailsHTMLAttributes<HTMLDetailsElement>) {
  return <details {...props} className={cx("ui-disclosure", className)} />;
}
export function DisclosureSummary({className, ...props}: HTMLAttributes<HTMLElement>) {
  return <summary {...props} className={cx("ui-disclosure-summary", className)} />;
}
