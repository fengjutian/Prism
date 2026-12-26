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
} from "@tanstack/react-table";
import type {
  Column,
  ColumnVisibilityState,
  Row,
  RowPinningState,
  Table as TanStackTable,
  Updater,
} from "@tanstack/react-table";
import type {Size} from "../internal/types";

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

export type PrismMeta<T> = {source?: ColumnType<T>; expand?: boolean};

export function columnKeyOf<T>(column: ColumnType<T>, index: number) {
  return String(column.key ?? column.dataIndex ?? index);
}

export function resolveUpdater<T>(updater: Updater<T>, current: T): T {
  return typeof updater === "function" ? (updater as (value: T) => T)(current) : updater;
}

export const features = tableFeatures({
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

export type TableColumn<T extends object> = Column<typeof features, T>;
export type TableInstance<T extends object> = TanStackTable<typeof features, T>;
export type TableRowType<T extends object> = Row<typeof features, T>;
