import {Download, RefreshCw, Search, X} from "lucide-react";
import {useEffect, useMemo, useState, type ReactNode} from "react";
import {Button} from "../form/button";
import {Input} from "../form/input";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import {Table, type TableProps} from "./table";
import {downloadTable, type DataTableRequest, type DataTableViewState} from "./dataTableTools";

const EMPTY_VIEW_STATE: DataTableViewState = {};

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
  exportOptions?: {format: "csv" | "excel"; filename?: string};
  batchActions?: (rows: T[], keys: string[]) => ReactNode;
  request?: DataTableRequest<T>;
  viewState?: DataTableViewState;
  onRequestError?: (error: unknown) => void;
};

export function DataTable<T extends object>({
  title,
  description,
  actions,
  searchable = true,
  searchPlaceholder,
  searchValue,
  onSearchChange,
  onRefresh,
  refreshing,
  onExport,
  exportLabel,
  exportOptions,
  batchActions,
  request,
  viewState = EMPTY_VIEW_STATE,
  onRequestError,
  dataSource = [],
  className,
  globalFilter,
  ...tableProps
}: DataTableProps<T>) {
  const locale = useUiLocale();
  const [localSearch, setLocalSearch] = useState("");
  const [requested, setRequested] = useState<{rows: T[]; total: number; loading: boolean} | null>(null);
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const viewStateKey = JSON.stringify(viewState);
  const stableViewState = useMemo(() => JSON.parse(viewStateKey) as DataTableViewState, [viewStateKey]);
  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    setRequested((current) => ({rows: current?.rows ?? [], total: current?.total ?? 0, loading: true}));
    request({...stableViewState, search: searchValue ?? localSearch}, controller.signal).then(
      (result) => setRequested({...result, loading: false}),
      (error) => {
        if (!controller.signal.aborted) {
          setRequested((current) => ({
            rows: current?.rows ?? [],
            total: current?.total ?? 0,
            loading: false,
          }));
          onRequestError?.(error);
        }
      },
    );
    return () => controller.abort();
  }, [request, stableViewState, searchValue, localSearch, onRequestError]);
  const rows = requested?.rows ?? dataSource;
  const query = searchValue ?? localSearch;
  const setQuery = (value: string) => {
    if (searchValue === undefined) setLocalSearch(value);
    onSearchChange?.(value);
    globalFilter?.onChange?.(value);
  };
  const header = useMemo(() => title != null || description != null, [title, description]);
  return (
    <section className={cx("ui-data-table", className)}>
      {(header || searchable || actions || onRefresh || onExport || exportOptions) && (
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
                placeholder={searchPlaceholder ?? locale.search}
                prefix={<Search size={15} />}
                suffix={
                  query ? (
                    <button
                      type="button"
                      className="ui-input-action"
                      aria-label={locale.clearSearch ?? locale.clear}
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
                {locale.refresh ?? "Refresh"}
              </Button>
            )}
            {onExport && (
              <Button icon={<Download size={15} />} onClick={() => onExport(rows)}>
                {exportLabel ?? locale.export ?? "Export"}
              </Button>
            )}
            {exportOptions && (
              <Button
                icon={<Download size={15} />}
                onClick={() => downloadTable(rows, exportOptions.format, exportOptions.filename)}
              >
                {exportLabel ?? locale.export ?? "Export"}
              </Button>
            )}
            {actions}
          </div>
        </header>
      )}
      {batchActions && selectedKeys.length > 0 && (
        <div className="ui-data-table-batch">
          <span>{locale.selectedCount?.(selectedKeys.length) ?? `${selectedKeys.length} selected`}</span>
          {batchActions(
            rows.filter((row) =>
              selectedKeys.includes(
                String(
                  typeof tableProps.rowKey === "function" ? tableProps.rowKey(row) : row[tableProps.rowKey],
                ),
              ),
            ),
            selectedKeys,
          )}
        </div>
      )}
      <Table
        {...tableProps}
        loading={requested?.loading ?? tableProps.loading}
        dataSource={rows}
        rowSelection={
          batchActions ? {selectedRowKeys: selectedKeys, onChange: setSelectedKeys} : tableProps.rowSelection
        }
        globalFilter={{...globalFilter, value: query}}
        pagination={
          request
            ? {
                ...(typeof tableProps.pagination === "object" ? tableProps.pagination : {}),
                total: requested?.total,
              }
            : tableProps.pagination
        }
      />
    </section>
  );
}
