import {useMemo} from "react";
import type {CSSProperties, ReactNode} from "react";
import {
  createSortedRowModel,
  rowSelectionFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import type {ColumnDef, RowSelectionState, Updater} from "@tanstack/react-table";
import {ArrowDown, ArrowUp, ChevronLeft, ChevronRight} from "lucide-react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";
import {useUiLocale} from "../internal/locale";
import {Empty} from "./empty";
import {Skeleton} from "./skeleton";
import {Spin} from "./spin";
import {Select} from "../form/select";

export type ColumnType<T> = {
  title?: ReactNode;
  dataIndex?: keyof T | string;
  key?: string;
  width?: number | string;
  align?: "left" | "right" | "center";
  render?: (value: any, record: T, index: number) => ReactNode;
  ellipsis?: boolean | {tooltip?: boolean};
  /** 传 true 按该列的值排序，或传比较函数；点击表头切换 升序 → 降序 → 取消。 */
  sorter?: boolean | ((a: T, b: T) => number);
};
export type TableColumnsType<T = any> = ColumnType<T>[];

export type TableProps<T> = {
  columns: TableColumnsType<T>;
  dataSource?: T[];
  rowKey: keyof T | ((record: T) => string);
  /** true = 转圈；skeleton = 用占位行（首屏不跳版）。 */
  loading?: boolean | "skeleton";
  /** false 或不传 = 不渲染分页；传对象 = 在表格底部渲染分页条（数据分页由调用方处理）。 */
  pagination?:
    | false
    | {
        current?: number;
        pageSize?: number;
        total?: number;
        onChange?: (page: number, pageSize: number) => void;
        pageSizeOptions?: number[];
        showTotal?: (total: number) => ReactNode;
      };
  scroll?: {x?: number | string};
  locale?: {emptyText?: ReactNode};
  onRow?: (record: T, index: number) => {onClick?: () => void};
  rowClassName?: (record: T, index: number) => string;
  /** 开启行选择：传入选中的 key 与回调，表头会出现全选框。 */
  rowSelection?: {
    selectedRowKeys: string[];
    onChange: (keys: string[], rows: T[]) => void;
    /** 某些行不允许选中（例如无权限）。 */
    getCheckboxProps?: (record: T) => {disabled?: boolean};
  };
  size?: Size;
  style?: CSSProperties;
  className?: string;
  "aria-label"?: string;
};

/** 列的唯一标识：key > dataIndex > 下标；提到模块级是为了让 useMemo 的依赖稳定。 */
function columnKeyOf<T>(column: ColumnType<T>, index: number) {
  return String(column.key ?? column.dataIndex ?? index);
}

const prismTableFeatures = tableFeatures({
  rowSelectionFeature,
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
});

export function Table<T extends object>({
  columns,
  dataSource = [],
  rowKey,
  loading,
  pagination,
  scroll,
  rowSelection,
  locale,
  onRow,
  rowClassName,
  size = "middle",
  style,
  className,
  "aria-label": ariaLabel,
}: TableProps<T>) {
  const uiLocale = useUiLocale();
  // 先收窄成独立常量，避免在 onChange 回调里丢失 pagination 的类型收窄。
  const pageBar = pagination ? pagination : null;
  const keyOf = (record: T, index: number) =>
    typeof rowKey === "function" ? rowKey(record) : String((record as any)[rowKey] ?? index);
  const selectionEnabled = Boolean(rowSelection);
  const selectedKeys = rowSelection?.selectedRowKeys ?? [];
  const selectedState = useMemo<RowSelectionState>(
    () => Object.fromEntries(selectedKeys.map((key) => [key, true])),
    [selectedKeys],
  );
  const tanstackColumns = useMemo(
    () =>
      columns.map((column, index) => {
        const field = column.dataIndex;
        const compare =
          typeof column.sorter === "function"
            ? column.sorter
            : (a: T, b: T) => {
                const left = field == null ? undefined : (a as any)[field];
                const right = field == null ? undefined : (b as any)[field];
                if (left === right) return 0;
                if (left == null) return -1;
                if (right == null) return 1;
                return left > right ? 1 : -1;
              };
        return {
          id: columnKeyOf(column, index),
          accessorFn: (record: T) => (field == null ? undefined : (record as any)[field]),
          enableSorting: Boolean(column.sorter),
          sortFn: column.sorter ? (rowA, rowB) => compare(rowA.original, rowB.original) : undefined,
        };
      }) as ColumnDef<typeof prismTableFeatures, T>[],
    [columns],
  );
  const onRowSelectionChange = (updater: Updater<RowSelectionState>) => {
    if (!rowSelection) return;
    const nextState = typeof updater === "function" ? updater(selectedState) : updater;
    const nextKeys = Object.keys(nextState).filter((key) => nextState[key]);
    rowSelection.onChange(
      nextKeys,
      dataSource.filter((record, index) => nextState[keyOf(record, index)]),
    );
  };
  const table = useTable({
    features: prismTableFeatures,
    columns: tanstackColumns,
    data: dataSource,
    getRowId: keyOf,
    enableMultiSort: false,
    enableRowSelection: (row) => !rowSelection?.getCheckboxProps?.(row.original).disabled,
    state: rowSelection ? {rowSelection: selectedState} : undefined,
    onRowSelectionChange,
  });
  const rows = table.getRowModel().rows;
  const allSelected = table.getIsAllRowsSelected();
  const someSelected = table.getIsSomeRowsSelected();

  const toggleAll = () => {
    if (!rowSelection) return;
    table.toggleAllRowsSelected(!allSelected, {deselectAll: allSelected});
  };
  return (
    <div className={cx("ui-table-wrap", size && `ui-table-${size}`, className)} style={style}>
      <div className="ui-table-scroll" style={scroll?.x ? {overflowX: "auto"} : undefined}>
        <table
          className="ui-table"
          aria-label={ariaLabel}
          style={scroll?.x ? {minWidth: scroll.x} : undefined}
        >
          <thead>
            <tr>
              {selectionEnabled && (
                <th className="ui-table-select">
                  <input
                    type="checkbox"
                    className="ui-table-checkbox"
                    checked={allSelected}
                    aria-label={uiLocale.selectAll}
                    ref={(node) => {
                      if (node) node.indeterminate = someSelected && !allSelected;
                    }}
                    onChange={toggleAll}
                  />
                </th>
              )}
              {columns.map((column, index) => {
                const sortable = Boolean(column.sorter);
                const tanstackColumn = table.getColumn(columnKeyOf(column, index));
                const sortOrder = tanstackColumn?.getIsSorted();
                const active = Boolean(sortOrder);
                return (
                  <th
                    key={columnKeyOf(column, index)}
                    style={{width: column.width, textAlign: column.align}}
                    aria-sort={active ? (sortOrder === "asc" ? "ascending" : "descending") : undefined}
                  >
                    {sortable ? (
                      <button
                        type="button"
                        className={cx("ui-table-sort", active && "is-active")}
                        onClick={tanstackColumn?.getToggleSortingHandler()}
                      >
                        {column.title}
                        {active && sortOrder === "desc" ? (
                          <ArrowDown size={12} aria-hidden="true" />
                        ) : (
                          <ArrowUp size={12} aria-hidden="true" />
                        )}
                      </button>
                    ) : (
                      column.title
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {dataSource.length === 0 ? (
              <tr className="ui-table-empty-row">
                <td colSpan={Math.max(1, columns.length + (selectionEnabled ? 1 : 0))}>
                  {loading === "skeleton" ? (
                    <div className="ui-table-skeleton">
                      {Array.from({length: 5}, (_, rowIndex) => (
                        <div key={rowIndex} className="ui-table-skeleton-row">
                          {columns.map((column, columnIndex) => (
                            <Skeleton
                              key={String(column.key ?? column.dataIndex ?? columnIndex)}
                              width={columnIndex === 0 ? "40%" : "85%"}
                            />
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
            ) : (
              rows.map((tanstackRow, index) => {
                const record = tanstackRow.original;
                const row = onRow?.(record, index) ?? {};
                return (
                  <tr
                    key={tanstackRow.id}
                    className={rowClassName?.(record, index)}
                    onClick={row.onClick}
                    style={row.onClick ? {cursor: "pointer"} : undefined}
                  >
                    {selectionEnabled && (
                      <td className="ui-table-select">
                        <input
                          type="checkbox"
                          className="ui-table-checkbox"
                          checked={tanstackRow.getIsSelected()}
                          disabled={!tanstackRow.getCanSelect()}
                          aria-label={uiLocale.selectRow}
                          onChange={(event) => tanstackRow.toggleSelected(event.target.checked)}
                          onClick={(event) => event.stopPropagation()}
                        />
                      </td>
                    )}
                    {columns.map((column, cellIndex) => {
                      const raw = column.dataIndex == null ? undefined : (record as any)[column.dataIndex];
                      const content = column.render ? column.render(raw, record, index) : raw;
                      return (
                        <td
                          key={String(column.key ?? column.dataIndex ?? cellIndex)}
                          style={{textAlign: column.align, width: column.width}}
                        >
                          {column.ellipsis ? (
                            <span
                              className="ui-cell-ellipsis"
                              title={typeof raw === "string" ? raw : undefined}
                            >
                              {content}
                            </span>
                          ) : (
                            content
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      {loading === true && dataSource.length > 0 && (
        <div className="ui-table-loading">
          <Spin />
        </div>
      )}
      {pageBar ? (
        <Pagination
          current={pageBar.current ?? 1}
          pageSize={pageBar.pageSize ?? 20}
          total={pageBar.total ?? dataSource.length}
          onChange={(page, pageSize) => pageBar.onChange?.(page, pageSize)}
          pageSizeOptions={pageBar.pageSizeOptions}
          showTotal={pageBar.showTotal}
        />
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Pagination                                                          */
/* ------------------------------------------------------------------ */

export type PaginationProps = {
  current: number;
  pageSize: number;
  total: number;
  /** 页码或每页条数变化时回调。改了每页条数时 page 一律回到 1。 */
  onChange: (page: number, pageSize: number) => void;
  pageSizeOptions?: number[];
  showTotal?: (total: number) => ReactNode;
  className?: string;
};

/** 页码序列：首尾两页 + 当前页附近，中间折叠成省略号。 */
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

/**
 * 分页器。**只管显示当前页**，取数是调用方的事（服务端分页时 total 由后端给）。
 */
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
        options={pageSizeOptions.map((size) => ({value: size, label: locale.pageSizeOption(size)}))}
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

/* ------------------------------------------------------------------ */
/* List                                                                */
/* ------------------------------------------------------------------ */
