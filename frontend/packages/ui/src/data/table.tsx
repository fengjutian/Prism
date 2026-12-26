import {useMemo, useRef, useState} from "react";
import type {CSSProperties, ReactNode} from "react";
import {
  cellSelectionFeature,
  cellSpanningFeature,
  columnFilteringFeature,
  columnGroupingFeature,
  columnOrderingFeature,
  columnPinningFeature,
  columnResizingFeature,
  columnSizingFeature,
  columnVisibilityFeature,
  createExpandedRowModel,
  createFilteredRowModel,
  createGroupedRowModel,
  createPaginatedRowModel,
  createSortedRowModel,
  globalFilteringFeature,
  rowAggregationFeature,
  rowExpandingFeature,
  rowPaginationFeature,
  rowPinningFeature,
  rowSelectionFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import type {
  ColumnDef,
  ColumnFiltersState,
  ColumnOrderState,
  ColumnPinningState,
  ColumnVisibilityState,
  ExpandedState,
  GroupingState,
  RowPinningState,
  RowSelectionState,
  SortingState,
  Updater,
} from "@tanstack/react-table";
import {useVirtualizer} from "@tanstack/react-virtual";
import {ArrowDown, ArrowUp, ChevronLeft, ChevronRight} from "lucide-react";
import {Input} from "../form/input";
import {Select} from "../form/select";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import type {Size} from "../internal/types";
import {Empty} from "./empty";
import {Skeleton} from "./skeleton";
import {Spin} from "./spin";

export type TableFilterFn<T> = (value: unknown, record: T, filterValue: unknown) => boolean;

export type ColumnType<T> = {
  title?: ReactNode;
  dataIndex?: keyof T | string;
  key?: string;
  width?: number | string;
  minWidth?: number;
  maxWidth?: number;
  align?: "left" | "right" | "center";
  render?: (value: any, record: T, index: number) => ReactNode;
  ellipsis?: boolean | {tooltip?: boolean};
  sorter?: boolean | ((a: T, b: T) => number);
  filterable?: boolean;
  filterFn?: TableFilterFn<T>;
  searchable?: boolean;
  hidden?: boolean;
  fixed?: "left" | "right";
  resizable?: boolean;
  groupable?: boolean;
  aggregate?: (records: T[]) => unknown;
  aggregatedRender?: (value: unknown, records: T[]) => ReactNode;
  editable?: boolean;
};

export type TableColumnsType<T = any> = ColumnType<T>[];
export type TableSort = {key: string; order: "asc" | "desc"};
export type TableFilters = Record<string, unknown>;
export type TablePagination =
  | false
  | {
      current?: number;
      pageSize?: number;
      total?: number;
      onChange?: (page: number, pageSize: number) => void;
      pageSizeOptions?: number[];
      showTotal?: (total: number) => ReactNode;
      client?: boolean;
    };

export type TableProps<T> = {
  columns: TableColumnsType<T>;
  dataSource?: T[];
  rowKey: keyof T | ((record: T) => string);
  loading?: boolean | "skeleton";
  pagination?: TablePagination;
  scroll?: {x?: number | string; y?: number | string};
  locale?: {emptyText?: ReactNode};
  onRow?: (record: T, index: number) => {onClick?: () => void};
  rowClassName?: (record: T, index: number) => string;
  rowSelection?: {
    selectedRowKeys: string[];
    onChange: (keys: string[], rows: T[]) => void;
    getCheckboxProps?: (record: T) => {disabled?: boolean};
  };
  sorting?: {value?: TableSort[]; onChange?: (value: TableSort[]) => void; multiple?: boolean};
  filters?: {value?: TableFilters; onChange?: (value: TableFilters) => void; manual?: boolean};
  globalFilter?: {value?: string; onChange?: (value: string) => void; manual?: boolean; placeholder?: string};
  columnVisibility?: {
    value?: ColumnVisibilityState;
    onChange?: (value: ColumnVisibilityState) => void;
    chooser?: boolean;
  };
  columnOrder?: {value?: string[]; onChange?: (value: string[]) => void};
  resizableColumns?: boolean;
  expandable?: {
    expandedRowRender: (record: T) => ReactNode;
    expandedRowKeys?: string[];
    onExpandedRowsChange?: (keys: string[]) => void;
  };
  grouping?: {value?: string[]; onChange?: (value: string[]) => void; manual?: boolean};
  rowPinning?: {top?: string[]; bottom?: string[]; onChange?: (value: RowPinningState) => void};
  virtual?: false | {height: number; rowHeight?: number; overscan?: number};
  onCellChange?: (record: T, columnKey: string, value: string) => void;
  size?: Size;
  style?: CSSProperties;
  className?: string;
  "aria-label"?: string;
};

type PrismMeta<T> = {source?: ColumnType<T>; expand?: boolean};

function columnKeyOf<T>(column: ColumnType<T>, index: number) {
  return String(column.key ?? column.dataIndex ?? index);
}

function resolveUpdater<T>(updater: Updater<T>, current: T): T {
  return typeof updater === "function" ? (updater as (value: T) => T)(current) : updater;
}

const features = tableFeatures({
  cellSelectionFeature,
  cellSpanningFeature,
  columnFilteringFeature,
  globalFilteringFeature,
  columnGroupingFeature,
  rowAggregationFeature,
  rowExpandingFeature,
  rowPaginationFeature,
  rowPinningFeature,
  columnOrderingFeature,
  columnPinningFeature,
  columnSizingFeature,
  columnResizingFeature,
  columnVisibilityFeature,
  rowSelectionFeature,
  rowSortingFeature,
  filteredRowModel: createFilteredRowModel(),
  groupedRowModel: createGroupedRowModel(),
  sortedRowModel: createSortedRowModel(),
  expandedRowModel: createExpandedRowModel(),
  paginatedRowModel: createPaginatedRowModel(),
});

export function Table<T extends object>(props: TableProps<T>) {
  const {
    columns,
    dataSource = [],
    rowKey,
    loading,
    pagination,
    scroll,
    locale,
    onRow,
    rowClassName,
    rowSelection,
    sorting,
    filters,
    globalFilter,
    columnVisibility,
    columnOrder,
    resizableColumns = false,
    expandable,
    grouping,
    rowPinning,
    virtual = false,
    onCellChange,
    size = "middle",
    style,
    className,
    "aria-label": ariaLabel,
  } = props;
  const uiLocale = useUiLocale();
  const scrollRef = useRef<HTMLDivElement>(null);
  const draggedColumn = useRef<string | null>(null);
  const pageBar = pagination || null;
  const keyOf = (record: T, index: number) =>
    typeof rowKey === "function" ? rowKey(record) : String((record as any)[rowKey] ?? index);

  const [ownSorting, setOwnSorting] = useState<SortingState>([]);
  const [ownFilters, setOwnFilters] = useState<ColumnFiltersState>([]);
  const [ownGlobal, setOwnGlobal] = useState("");
  const [ownVisibility, setOwnVisibility] = useState<ColumnVisibilityState>(() =>
    Object.fromEntries(columns.map((column, index) => [columnKeyOf(column, index), !column.hidden])),
  );
  const [ownOrder, setOwnOrder] = useState<ColumnOrderState>([]);
  const [ownExpanded, setOwnExpanded] = useState<ExpandedState>({});
  const [ownGrouping, setOwnGrouping] = useState<GroupingState>([]);
  const [ownPinning, setOwnPinning] = useState<RowPinningState>({top: [], bottom: []});
  const [ownPage, setOwnPage] = useState({pageIndex: 0, pageSize: pageBar?.pageSize ?? 20});

  const sortingState = sorting?.value
    ? sorting.value.map(({key, order}) => ({id: key, desc: order === "desc"}))
    : ownSorting;
  const filterState = filters?.value
    ? Object.entries(filters.value).map(([id, value]) => ({id, value}))
    : ownFilters;
  const globalState = globalFilter?.value ?? ownGlobal;
  const visibilityState = columnVisibility?.value ?? ownVisibility;
  const orderState = columnOrder?.value ?? ownOrder;
  const expandedState: ExpandedState = expandable?.expandedRowKeys
    ? Object.fromEntries(expandable.expandedRowKeys.map((key) => [key, true]))
    : ownExpanded;
  const groupingState = grouping?.value ?? ownGrouping;
  const rowPinningState = rowPinning
    ? {top: rowPinning.top ?? [], bottom: rowPinning.bottom ?? []}
    : ownPinning;
  const pageState = {
    pageIndex: pageBar?.current == null ? ownPage.pageIndex : Math.max(0, pageBar.current - 1),
    pageSize: pageBar?.pageSize ?? ownPage.pageSize,
  };
  const selectedKeys = rowSelection?.selectedRowKeys ?? [];
  const selectedState = useMemo<RowSelectionState>(
    () => Object.fromEntries(selectedKeys.map((key) => [key, true])),
    [selectedKeys],
  );
  const columnPinning = useMemo<ColumnPinningState>(
    () => ({
      start: columns.flatMap((column, index) =>
        column.fixed === "left" ? [columnKeyOf(column, index)] : [],
      ),
      end: columns.flatMap((column, index) => (column.fixed === "right" ? [columnKeyOf(column, index)] : [])),
    }),
    [columns],
  );

  const definitions = useMemo(() => {
    const result: ColumnDef<typeof features, T>[] = columns.map((column, index) => {
      const id = columnKeyOf(column, index);
      const field = column.dataIndex;
      const defaultCompare = (a: T, b: T) => {
        const left = field == null ? undefined : (a as any)[field];
        const right = field == null ? undefined : (b as any)[field];
        if (left === right) return 0;
        if (left == null) return -1;
        if (right == null) return 1;
        return left > right ? 1 : -1;
      };
      return {
        id,
        accessorFn: (record) => (field == null ? undefined : (record as any)[field]),
        enableSorting: Boolean(column.sorter),
        sortFn: column.sorter
          ? (a, b) =>
              typeof column.sorter === "function"
                ? column.sorter(a.original, b.original)
                : defaultCompare(a.original, b.original)
          : undefined,
        enableColumnFilter: Boolean(column.filterable),
        enableGlobalFilter: column.searchable !== false && field != null,
        filterFn: column.filterFn
          ? (row, columnId, value) => column.filterFn?.(row.getValue(columnId), row.original, value) ?? true
          : "auto",
        enableGrouping: Boolean(column.groupable),
        aggregationFn: column.aggregate
          ? {aggregate: ({rows}) => column.aggregate?.(rows.map((row) => row.original))}
          : undefined,
        enableResizing: column.resizable ?? resizableColumns,
        size: typeof column.width === "number" ? column.width : 150,
        minSize: column.minWidth ?? 48,
        maxSize: column.maxWidth ?? 1200,
        meta: {source: column} satisfies PrismMeta<T>,
      };
    });
    if (expandable) {
      result.unshift({
        id: "__expand",
        enableSorting: false,
        enableColumnFilter: false,
        enableGlobalFilter: false,
        enableGrouping: false,
        enableResizing: false,
        size: 42,
        minSize: 42,
        maxSize: 42,
        meta: {expand: true} satisfies PrismMeta<T>,
      });
    }
    return result;
  }, [columns, expandable, resizableColumns]);

  const table = useTable({
    features,
    columns: definitions,
    data: dataSource,
    getRowId: keyOf,
    getRowCanExpand: () => Boolean(expandable),
    enableMultiSort: sorting?.multiple ?? false,
    enableRowSelection: (row) => !rowSelection?.getCheckboxProps?.(row.original).disabled,
    enableColumnResizing: resizableColumns || columns.some((column) => column.resizable),
    columnResizeMode: "onChange",
    manualFiltering: Boolean(filters?.manual || globalFilter?.manual),
    manualGrouping: Boolean(grouping?.manual),
    manualPagination: !pageBar?.client,
    pageCount: pageBar
      ? Math.max(1, Math.ceil((pageBar.total ?? dataSource.length) / pageState.pageSize))
      : undefined,
    state: {
      sorting: sortingState,
      columnFilters: filterState,
      globalFilter: globalState,
      columnVisibility: visibilityState,
      columnOrder: orderState,
      columnPinning,
      expanded: expandedState,
      grouping: groupingState,
      rowPinning: rowPinningState,
      pagination: pageState,
      ...(rowSelection ? {rowSelection: selectedState} : {}),
    },
    onSortingChange: (updater) => {
      const next = resolveUpdater(updater, sortingState);
      setOwnSorting(next);
      sorting?.onChange?.(next.map(({id, desc}) => ({key: id, order: desc ? "desc" : "asc"})));
    },
    onColumnFiltersChange: (updater) => {
      const next = resolveUpdater(updater, filterState);
      setOwnFilters(next);
      filters?.onChange?.(Object.fromEntries(next.map(({id, value}) => [id, value])));
    },
    onGlobalFilterChange: (updater) => {
      const next = String(resolveUpdater(updater, globalState) ?? "");
      setOwnGlobal(next);
      globalFilter?.onChange?.(next);
    },
    onColumnVisibilityChange: (updater) => {
      const next = resolveUpdater(updater, visibilityState);
      setOwnVisibility(next);
      columnVisibility?.onChange?.(next);
    },
    onColumnOrderChange: (updater) => {
      const next = resolveUpdater(updater, orderState);
      setOwnOrder(next);
      columnOrder?.onChange?.(next);
    },
    onExpandedChange: (updater) => {
      const next = resolveUpdater(updater, expandedState);
      setOwnExpanded(next);
      if (next !== true) expandable?.onExpandedRowsChange?.(Object.keys(next).filter((key) => next[key]));
    },
    onGroupingChange: (updater) => {
      const next = resolveUpdater(updater, groupingState);
      setOwnGrouping(next);
      grouping?.onChange?.(next);
    },
    onRowPinningChange: (updater) => {
      const next = resolveUpdater(updater, rowPinningState);
      setOwnPinning(next);
      rowPinning?.onChange?.(next);
    },
    onPaginationChange: (updater) => {
      const next = resolveUpdater(updater, pageState);
      setOwnPage(next);
      pageBar?.onChange?.(next.pageIndex + 1, next.pageSize);
    },
    onRowSelectionChange: (updater) => {
      if (!rowSelection) return;
      const next = resolveUpdater(updater, selectedState);
      const keys = Object.keys(next).filter((key) => next[key]);
      rowSelection.onChange(
        keys,
        dataSource.filter((record, index) => next[keyOf(record, index)]),
      );
    },
  });

  const rows = rowPinning
    ? [...table.getTopRows(), ...table.getCenterRows(), ...table.getBottomRows()]
    : table.getRowModel().rows;
  const virtualizer = useVirtualizer({
    count: virtual ? rows.length : 0,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => (virtual ? (virtual.rowHeight ?? 40) : 40),
    overscan: virtual ? (virtual.overscan ?? 8) : 0,
  });
  const virtualItems = virtual ? virtualizer.getVirtualItems() : [];
  const renderedRows = virtualItems.length ? virtualItems.map((item) => rows[item.index]) : rows;
  const topSpace = virtualItems.length ? virtualItems[0].start : 0;
  const bottomSpace = virtualItems.length ? virtualizer.getTotalSize() - (virtualItems.at(-1)?.end ?? 0) : 0;
  const visibleColumns = table.getVisibleLeafColumns();
  const selectionEnabled = Boolean(rowSelection);
  const colSpan = Math.max(1, visibleColumns.length + (selectionEnabled ? 1 : 0));

  const pinnedStyle = (column: (typeof visibleColumns)[number]): CSSProperties => {
    const pinned = column.getIsPinned();
    if (!pinned) return {};
    return {
      position: "sticky",
      left: pinned === "start" ? column.getStart("start") : undefined,
      right: pinned === "end" ? column.getAfter("end") : undefined,
      zIndex: 2,
    };
  };

  const renderRow = (row: (typeof rows)[number], displayIndex: number) => {
    const record = row.original;
    const rowProps = onRow?.(record, displayIndex) ?? {};
    return (
      <tbody key={row.id} className={row.getIsPinned() ? `ui-table-pinned-${row.getIsPinned()}` : undefined}>
        <tr
          className={cx(rowClassName?.(record, displayIndex), row.getIsGrouped() && "ui-table-group-row")}
          onClick={rowProps.onClick}
          style={rowProps.onClick ? {cursor: "pointer"} : undefined}
        >
          {selectionEnabled && (
            <td className="ui-table-select">
              <input
                type="checkbox"
                className="ui-table-checkbox"
                checked={row.getIsSelected()}
                disabled={!row.getCanSelect()}
                aria-label={uiLocale.selectRow}
                onChange={(event) => row.toggleSelected(event.target.checked)}
                onClick={(event) => event.stopPropagation()}
              />
            </td>
          )}
          {row.getVisibleCells().map((cell) => {
            const meta = cell.column.columnDef.meta as PrismMeta<T> | undefined;
            const source = meta?.source;
            if (meta?.expand) {
              return (
                <td key={cell.id} className="ui-table-expand-cell">
                  <button
                    type="button"
                    className="ui-table-expand"
                    aria-expanded={row.getIsExpanded()}
                    onClick={row.getToggleExpandedHandler()}
                  >
                    {row.getIsExpanded() ? "−" : "+"}
                  </button>
                </td>
              );
            }
            const raw = cell.getValue();
            const leafRecords = row.getLeafRows().map((leaf) => leaf.original);
            let content: ReactNode;
            if (cell.getIsPlaceholder()) content = null;
            else if (cell.getIsGrouped()) {
              content = (
                <button
                  type="button"
                  className="ui-table-group-toggle"
                  onClick={row.getToggleExpandedHandler()}
                >
                  {row.getIsExpanded() ? "−" : "+"} {String(raw ?? "")} ({row.subRows.length})
                </button>
              );
            } else if (cell.getIsAggregated() && source?.aggregatedRender) {
              content = source.aggregatedRender(raw, leafRecords);
            } else if (source?.editable && onCellChange) {
              content = (
                <input
                  className="ui-table-cell-input"
                  defaultValue={raw == null ? "" : String(raw)}
                  onBlur={(event) => onCellChange(record, cell.column.id, event.target.value)}
                />
              );
            } else content = source?.render ? source.render(raw, record, displayIndex) : (raw as ReactNode);
            return (
              <td
                key={cell.id}
                className={cx(cell.column.getIsPinned() && "ui-table-cell-pinned")}
                style={{
                  textAlign: source?.align,
                  width:
                    source?.width ??
                    (source?.resizable || resizableColumns ? cell.column.getSize() : undefined),
                  minWidth: source?.resizable || resizableColumns ? cell.column.getSize() : undefined,
                  ...pinnedStyle(cell.column),
                }}
              >
                {source?.ellipsis ? (
                  <span className="ui-cell-ellipsis" title={typeof raw === "string" ? raw : undefined}>
                    {content}
                  </span>
                ) : (
                  content
                )}
              </td>
            );
          })}
        </tr>
        {expandable && row.getIsExpanded() && !row.getIsGrouped() && (
          <tr className="ui-table-expanded-row">
            <td colSpan={colSpan}>{expandable.expandedRowRender(record)}</td>
          </tr>
        )}
      </tbody>
    );
  };

  return (
    <div
      className={cx("ui-table-wrap", size && `ui-table-${size}`, className)}
      style={style}
      aria-busy={loading === true || loading === "skeleton" || undefined}
    >
      {(globalFilter || columnVisibility?.chooser) && (
        <div className="ui-table-toolbar">
          {globalFilter && (
            <Input
              value={globalState}
              placeholder={globalFilter.placeholder ?? "Search"}
              onChange={(event) => table.setGlobalFilter(event.target.value)}
            />
          )}
          {columnVisibility?.chooser && (
            <details className="ui-table-column-chooser">
              <summary>Columns</summary>
              <div className="ui-table-column-menu">
                {table
                  .getAllLeafColumns()
                  .filter((column) => column.id !== "__expand")
                  .map((column) => (
                    <label key={column.id}>
                      <input
                        type="checkbox"
                        checked={column.getIsVisible()}
                        onChange={column.getToggleVisibilityHandler()}
                      />
                      {(column.columnDef.meta as PrismMeta<T> | undefined)?.source?.title ?? column.id}
                    </label>
                  ))}
              </div>
            </details>
          )}
        </div>
      )}
      <div
        ref={scrollRef}
        className="ui-table-scroll"
        style={{
          overflowX: scroll?.x ? "auto" : undefined,
          overflowY: scroll?.y || virtual ? "auto" : undefined,
          maxHeight: virtual ? virtual.height : scroll?.y,
        }}
      >
        <table
          className="ui-table"
          aria-label={ariaLabel}
          style={scroll?.x ? {minWidth: scroll.x} : undefined}
        >
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {selectionEnabled && (
                  <th className="ui-table-select">
                    <input
                      type="checkbox"
                      className="ui-table-checkbox"
                      checked={table.getIsAllRowsSelected()}
                      aria-label={uiLocale.selectAll}
                      ref={(node) => {
                        if (node)
                          node.indeterminate = table.getIsSomeRowsSelected() && !table.getIsAllRowsSelected();
                      }}
                      onChange={() =>
                        table.toggleAllRowsSelected(!table.getIsAllRowsSelected(), {
                          deselectAll: table.getIsAllRowsSelected(),
                        })
                      }
                    />
                  </th>
                )}
                {group.headers.map((header) => {
                  const meta = header.column.columnDef.meta as PrismMeta<T> | undefined;
                  const source = meta?.source;
                  const order = header.column.getIsSorted();
                  return (
                    <th
                      key={header.id}
                      className={cx(header.column.getIsPinned() && "ui-table-cell-pinned")}
                      draggable={Boolean(columnOrder) && !meta?.expand}
                      onDragStart={() => {
                        draggedColumn.current = header.column.id;
                      }}
                      onDragOver={(event) => {
                        if (draggedColumn.current) event.preventDefault();
                      }}
                      onDrop={() => {
                        const from = draggedColumn.current;
                        const to = header.column.id;
                        draggedColumn.current = null;
                        if (!from || from === to) return;
                        const current = table.getAllLeafColumns().map((column) => column.id);
                        const targetIndex = current.indexOf(to);
                        const next = current.filter((id) => id !== from);
                        next.splice(targetIndex, 0, from);
                        table.setColumnOrder(next);
                      }}
                      style={{
                        width:
                          source?.width ??
                          (meta?.expand
                            ? 42
                            : source?.resizable || resizableColumns
                              ? header.getSize()
                              : undefined),
                        minWidth: meta?.expand
                          ? 42
                          : source?.resizable || resizableColumns
                            ? header.getSize()
                            : undefined,
                        textAlign: source?.align,
                        ...pinnedStyle(header.column),
                      }}
                      aria-sort={order ? (order === "asc" ? "ascending" : "descending") : undefined}
                    >
                      {meta?.expand ? null : header.column.getCanSort() ? (
                        <button
                          type="button"
                          className={cx("ui-table-sort", order && "is-active")}
                          onClick={header.column.getToggleSortingHandler()}
                        >
                          {source?.title}
                          {order === "desc" ? <ArrowDown size={12} /> : <ArrowUp size={12} />}
                        </button>
                      ) : (
                        source?.title
                      )}
                      {header.column.getCanResize() && (
                        <div
                          role="separator"
                          aria-orientation="vertical"
                          className={cx("ui-table-resizer", header.column.getIsResizing() && "is-resizing")}
                          onMouseDown={header.getResizeHandler()}
                          onTouchStart={header.getResizeHandler()}
                          onDoubleClick={() => header.column.resetSize()}
                        />
                      )}
                    </th>
                  );
                })}
              </tr>
            ))}
            {columns.some((column) => column.filterable) && (
              <tr className="ui-table-filter-row">
                {selectionEnabled && <th />}
                {visibleColumns.map((column) => {
                  const source = (column.columnDef.meta as PrismMeta<T> | undefined)?.source;
                  return (
                    <th key={column.id} style={pinnedStyle(column)}>
                      {source?.filterable && (
                        <Input
                          size="small"
                          value={String(column.getFilterValue() ?? "")}
                          onChange={(event) => column.setFilterValue(event.target.value)}
                        />
                      )}
                    </th>
                  );
                })}
              </tr>
            )}
          </thead>
          {dataSource.length === 0 ? (
            <tbody>
              <tr className="ui-table-empty-row">
                <td colSpan={colSpan}>
                  {loading === "skeleton" ? (
                    <div className="ui-table-skeleton">
                      {Array.from({length: 5}, (_, rowIndex) => (
                        <div key={rowIndex} className="ui-table-skeleton-row">
                          {columns.map((column, index) => (
                            <Skeleton key={columnKeyOf(column, index)} width={index === 0 ? "40%" : "85%"} />
                          ))}
                        </div>
                      ))}
                    </div>
                  ) : loading ? (
                    <div className="ui-card-loading">
                      <Spin />
                    </div>
                  ) : (
                    (locale?.emptyText ?? <Empty description={uiLocale.noData} />)
                  )}
                </td>
              </tr>
            </tbody>
          ) : (
            <>
              {topSpace > 0 && (
                <tbody aria-hidden="true">
                  <tr>
                    <td colSpan={colSpan} style={{height: topSpace, padding: 0}} />
                  </tr>
                </tbody>
              )}
              {renderedRows.map((row, index) => renderRow(row, virtualItems[index]?.index ?? index))}
              {bottomSpace > 0 && (
                <tbody aria-hidden="true">
                  <tr>
                    <td colSpan={colSpan} style={{height: bottomSpace, padding: 0}} />
                  </tr>
                </tbody>
              )}
            </>
          )}
        </table>
      </div>
      {loading === true && dataSource.length > 0 && (
        <div className="ui-table-loading">
          <Spin />
        </div>
      )}
      {pageBar && (
        <Pagination
          current={pageState.pageIndex + 1}
          pageSize={pageState.pageSize}
          total={
            pageBar.total ??
            (pageBar.client ? table.getPrePaginatedRowModel().rows.length : dataSource.length)
          }
          onChange={(page, pageSize) => table.setPagination({pageIndex: page - 1, pageSize})}
          pageSizeOptions={pageBar.pageSizeOptions}
          showTotal={pageBar.showTotal}
        />
      )}
    </div>
  );
}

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
