/** 加载指示器。 */
import {LoaderCircle} from "lucide-react";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import type {Size} from "../internal/types";

export function Spin({size = "middle", className}: {size?: Size; className?: string}) {
  const locale = useUiLocale();
  return (
    <span className={cx("ui-spin", `ui-spin-${size}`, className)} role="status" aria-label={locale.loading}>
      <LoaderCircle className="ui-spin-icon" aria-hidden="true" />
    </span>
  );
}
