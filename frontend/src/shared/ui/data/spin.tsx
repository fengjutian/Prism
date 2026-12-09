/** 加载指示器。 */
import {LoaderCircle} from "lucide-react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";

export function Spin({size = "middle", className}: {size?: Size; className?: string}) {
  return (
    <span className={cx("ui-spin", `ui-spin-${size}`, className)} role="status" aria-label="加载中">
      <LoaderCircle className="ui-spin-icon" aria-hidden="true" />
    </span>
  );
}
