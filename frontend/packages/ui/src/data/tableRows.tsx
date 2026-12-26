import type {CSSProperties, ReactNode} from "react";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";
import type {PrismMeta, TableColumn, TableProps, TableRowType} from "./tableModel";

export type TableRowProps<T extends object> = {
  row: TableRowType<T>;
  displayIndex: number;
  selectionEnabled: boolean;
  resizableColumns: boolean;
  colSpan: number;
  expandable?: TableProps<T>["expandable"];
  onRow?: TableProps<T>["onRow"];
  rowClassName?: TableProps<T>["rowClassName"];
  onCellChange?: TableProps<T>["onCellChange"];
  pinnedStyle: (column: TableColumn<T>) => CSSProperties;
};

export function TableRow<T extends object>({
  row,
  displayIndex,
  selectionEnabled,
  resizableColumns,
  colSpan,
  expandable,
  onRow,
  rowClassName,
  onCellChange,
  pinnedStyle,
}: TableRowProps<T>) {
  const uiLocale = useUiLocale();
  const record = row.original;
  const rowProps = onRow?.(record, displayIndex) ?? {};
  return (
    <tbody className={row.getIsPinned() ? `ui-table-pinned-${row.getIsPinned()}` : undefined}>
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
}
