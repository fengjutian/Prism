import type {ComponentProps} from "react";
export function BasicTable(props: ComponentProps<"table">) {
  return (
    <div className="ctl-table-scroll">
      <table {...props} className={`ctl-table ${props.className ?? ""}`} />
    </div>
  );
}
