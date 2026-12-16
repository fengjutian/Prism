import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {Table} from "./table";

let root: Root | null = null;

const rows = [
  {id: "1", name: "Alpha", status: "ready", count: 2},
  {id: "2", name: "Beta", status: "busy", count: 4},
  {id: "3", name: "Gamma", status: "ready", count: 6},
];

async function mount(ui: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(ui));
  return container;
}

function bodyText(container: HTMLElement) {
  return Array.from(container.querySelectorAll("tbody tr:not(.ui-table-expanded-row)"))
    .map((row) => row.textContent)
    .join("|");
}

describe("Table advanced capabilities", () => {
  beforeEach(() => {
    (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    root = null;
    document.body.innerHTML = "";
  });

  it("supports global and column filtering", async () => {
    const container = await mount(
      <Table
        rowKey="id"
        dataSource={rows}
        globalFilter={{value: "Alpha"}}
        filters={{value: {status: "ready"}}}
        columns={[
          {title: "Name", dataIndex: "name", searchable: true},
          {title: "Status", dataIndex: "status", filterable: true},
        ]}
      />,
    );
    expect(bodyText(container)).toContain("Alpha");
    expect(bodyText(container)).not.toContain("Beta");
    expect(bodyText(container)).not.toContain("Gamma");
  });

  it("supports client pagination", async () => {
    const container = await mount(
      <Table
        rowKey="id"
        dataSource={rows}
        pagination={{client: true, current: 2, pageSize: 1}}
        columns={[{title: "Name", dataIndex: "name"}]}
      />,
    );
    expect(bodyText(container)).toContain("Beta");
    expect(bodyText(container)).not.toContain("Alpha");
  });

  it("supports visibility, pinned columns, resizing and the chooser", async () => {
    const container = await mount(
      <Table
        rowKey="id"
        dataSource={rows}
        resizableColumns
        columnVisibility={{value: {status: false}, chooser: true}}
        columns={[
          {title: "Name", dataIndex: "name", fixed: "left"},
          {title: "Status", dataIndex: "status"},
        ]}
      />,
    );
    expect(container.querySelectorAll("th .ui-table-resizer").length).toBeGreaterThan(0);
    expect(container.querySelector(".ui-table-cell-pinned")).not.toBeNull();
    expect(container.querySelector(".ui-table-column-chooser")).not.toBeNull();
    expect(bodyText(container)).not.toContain("ready");
  });

  it("supports drag-based column ordering", async () => {
    const onChange = vi.fn();
    const container = await mount(
      <Table
        rowKey="id"
        dataSource={rows.slice(0, 1)}
        columnOrder={{onChange}}
        columns={[
          {title: "Name", dataIndex: "name"},
          {title: "Status", dataIndex: "status"},
        ]}
      />,
    );
    const headers = container.querySelectorAll("thead th");
    await act(async () => {
      headers[0].dispatchEvent(new Event("dragstart", {bubbles: true}));
      headers[1].dispatchEvent(new Event("drop", {bubbles: true}));
    });
    expect(onChange).toHaveBeenCalledWith(["status", "name"]);
  });

  it("supports expandable rows and controlled expansion callbacks", async () => {
    const onExpandedRowsChange = vi.fn();
    const container = await mount(
      <Table
        rowKey="id"
        dataSource={rows.slice(0, 1)}
        expandable={{expandedRowRender: (record) => `Details:${record.name}`, onExpandedRowsChange}}
        columns={[{title: "Name", dataIndex: "name"}]}
      />,
    );
    await act(async () => {
      (container.querySelector("button.ui-table-expand") as HTMLButtonElement).click();
    });
    expect(container.textContent).toContain("Details:Alpha");
    expect(onExpandedRowsChange).toHaveBeenCalledWith(["1"]);
  });

  it("supports grouping and aggregation", async () => {
    const container = await mount(
      <Table
        rowKey="id"
        dataSource={rows}
        grouping={{value: ["status"]}}
        columns={[
          {title: "Status", dataIndex: "status", groupable: true},
          {
            title: "Count",
            dataIndex: "count",
            aggregate: (records) => records.reduce((sum, row) => sum + row.count, 0),
          },
        ]}
      />,
    );
    expect(container.querySelectorAll(".ui-table-group-row").length).toBe(2);
    expect(container.textContent).toContain("ready");
  });

  it("supports inline editing callbacks", async () => {
    const onCellChange = vi.fn();
    const container = await mount(
      <Table
        rowKey="id"
        dataSource={rows.slice(0, 1)}
        onCellChange={onCellChange}
        columns={[{title: "Name", dataIndex: "name", editable: true}]}
      />,
    );
    const input = container.querySelector("tbody input") as HTMLInputElement;
    input.value = "Changed";
    await act(async () => input.dispatchEvent(new FocusEvent("focusout", {bubbles: true})));
    expect(onCellChange).toHaveBeenCalledWith(rows[0], "name", "Changed");
  });
});
