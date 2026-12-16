import {Download, RefreshCw, Search, X} from "lucide-react";
import {useMemo, useState, type ReactNode} from "react";
import {Button} from "../form/button";
import {Input} from "../form/input";
import {cx} from "../internal/cx";
import {Table, type TableProps} from "./table";

export type DataTableProps<T extends object> = TableProps<T> & {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  searchable?: boolean;
  searchPlaceholder?: string;
  searchValue?: string;
  onSearchChange?: (value: string) => void;
  onRefresh?: () => void;
  refreshing?: boolean;
  onExport?: (rows: T[]) => void;
  exportLabel?: string;
};

export function DataTable<T extends object>({
  title,
  description,
  actions,
  searchable = true,
  searchPlaceholder = "Search",
  searchValue,
  onSearchChange,
  onRefresh,
  refreshing,
  onExport,
  exportLabel = "Export",
  dataSource = [],
  className,
  globalFilter,
  ...tableProps
}: DataTableProps<T>) {
  const [localSearch, setLocalSearch] = useState("");
  const query = searchValue ?? localSearch;
  const setQuery = (value: string) => {
    if (searchValue === undefined) setLocalSearch(value);
    onSearchChange?.(value);
    globalFilter?.onChange?.(value);
  };
  const header = useMemo(() => title != null || description != null, [title, description]);
  return (
    <section className={cx("ui-data-table", className)}>
      {(header || searchable || actions || onRefresh || onExport) && (
        <header className="ui-data-table-toolbar">
          {header && (
            <div className="ui-data-table-heading">
              {title && <h2>{title}</h2>}
              {description && <p>{description}</p>}
            </div>
          )}
          <div className="ui-data-table-actions">
            {searchable && (
              <Input
                value={query}
                placeholder={searchPlaceholder}
                prefix={<Search size={15} />}
                suffix={
                  query ? (
                    <button
                      type="button"
                      className="ui-input-action"
                      aria-label="Clear search"
                      onClick={() => setQuery("")}
                    >
                      <X size={14} />
                    </button>
                  ) : undefined
                }
                onChange={(event) => setQuery(event.target.value)}
              />
            )}
            {onRefresh && (
              <Button icon={<RefreshCw size={15} />} loading={refreshing} onClick={onRefresh}>
                Refresh
              </Button>
            )}
            {onExport && (
              <Button icon={<Download size={15} />} onClick={() => onExport(dataSource)}>
                {exportLabel}
              </Button>
            )}
            {actions}
          </div>
        </header>
      )}
      <Table {...tableProps} dataSource={dataSource} globalFilter={{...globalFilter, value: query}} />
    </section>
  );
}
