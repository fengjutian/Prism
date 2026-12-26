import {ChevronLeft, ChevronRight} from "lucide-react";
import type {ReactNode} from "react";
import {Select} from "../form/select";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";

export type PaginationProps = {
  current: number;
  pageSize: number;
  total: number;
  onChange: (page: number, pageSize: number) => void;
  pageSizeOptions?: number[];
  showTotal?: (total: number) => ReactNode;
  className?: string;
};

function pageWindow(current: number, pages: number): (number | "gap")[] {
  if (pages <= 7) return Array.from({length: pages}, (_, index) => index + 1);
  const wanted = new Set([1, pages, current - 1, current, current + 1]);
  const visible = [...wanted].filter((page) => page >= 1 && page <= pages).sort((a, b) => a - b);
  const out: (number | "gap")[] = [];
  visible.forEach((page, index) => {
    if (index > 0 && page - visible[index - 1] > 1) out.push("gap");
    out.push(page);
  });
  return out;
}

export function Pagination({
  current,
  pageSize,
  total,
  onChange,
  pageSizeOptions = [10, 20, 50],
  showTotal,
  className,
}: PaginationProps) {
  const locale = useUiLocale();
  const pages = Math.max(1, Math.ceil(total / Math.max(1, pageSize)));
  const safeCurrent = Math.min(Math.max(1, current), pages);
  const go = (page: number) => onChange(Math.min(Math.max(1, page), pages), pageSize);
  return (
    <div className={cx("ui-pagination", className)}>
      {showTotal && <span className="ui-pagination-total">{showTotal(total)}</span>}
      <Select
        className="ui-pagination-size"
        value={pageSize}
        label={locale.pageSize}
        size="small"
        onChange={(value) => onChange(1, Number(value))}
        options={pageSizeOptions.map((option) => ({value: option, label: locale.pageSizeOption(option)}))}
      />
      <button
        type="button"
        className="ui-pagination-step"
        onClick={() => go(safeCurrent - 1)}
        disabled={safeCurrent <= 1}
        aria-label={locale.prevPage}
      >
        <ChevronLeft size={16} />
      </button>
      {pageWindow(safeCurrent, pages).map((item, index) =>
        item === "gap" ? (
          <span key={`gap-${index}`} className="ui-pagination-gap">
            …
          </span>
        ) : (
          <button
            key={item}
            type="button"
            className={cx("ui-pagination-page", item === safeCurrent && "is-active")}
            aria-current={item === safeCurrent ? "page" : undefined}
            onClick={() => go(item)}
          >
            {item}
          </button>
        ),
      )}
      <button
        type="button"
        className="ui-pagination-step"
        onClick={() => go(safeCurrent + 1)}
        disabled={safeCurrent >= pages}
        aria-label={locale.nextPage}
      >
        <ChevronRight size={16} />
      </button>
    </div>
  );
}
