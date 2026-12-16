import type {ComponentProps} from "react";
export function BasicTable(props: ComponentProps<"table">) {
  return (
    <div className="ctl-table-scroll">
      <table {...props} className={`ctl-table ${props.className ?? ""}`} />
    </div>
  );
}

/** @deprecated Use BasicTable for native table markup or Table/DataTable for column-driven data. */
export const SimpleTable = BasicTable;
