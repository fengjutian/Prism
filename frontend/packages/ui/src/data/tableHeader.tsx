import type {CSSProperties} from "react";
import {ArrowDown, ArrowUp} from "lucide-react";
import {Input} from "../form/input";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import type {PrismMeta, TableColumn, TableInstance, TableProps} from "./tableModel";

export type TableHeaderProps<T extends object> = {
  table: TableInstance<T>;
  columns: TableProps<T>["columns"];
  selectionEnabled: boolean;
  resizableColumns: boolean;
  columnOrder?: TableProps<T>["columnOrder"];
  draggedColumn: {current: string | null};
  pinnedStyle: (column: TableColumn<T>) => CSSProperties;
};

export function TableHeader<T extends object>({
  table,
  columns,
  selectionEnabled,
  resizableColumns,
  columnOrder,
  draggedColumn,
  pinnedStyle,
}: TableHeaderProps<T>) {
  const uiLocale = useUiLocale();
  const visibleColumns = table.getVisibleLeafColumns();
  return (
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
  );
}
