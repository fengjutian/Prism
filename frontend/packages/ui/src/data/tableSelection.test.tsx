import {useState} from "react";
import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {Table} from "./table";

/**
 * 行选择：单行勾选 / 表头全选 / 取消全选，都通过受控的 `selectedRowKeys` 回传。
 */

let root: Root | null = null;

const rows = [
  {id: "a", name: "甲"},
  {id: "b", name: "乙"},
  {id: "c", name: "丙"},
];

const columns = [
  {title: "名称", dataIndex: "name"},
  {title: "ID", dataIndex: "id"},
];

function Harness({onChange}: {onChange?: (keys: string[]) => void}) {
  const [keys, setKeys] = useState<string[]>([]);
  return (
    <Table
      columns={columns}
      dataSource={rows}
      rowKey="id"
      rowSelection={{
        selectedRowKeys: keys,
        onChange: (next) => {
          setKeys(next);
          onChange?.(next);
        },
      }}
    />
  );
}

async function mount(ui: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(ui);
  });
  return container;
}

function checkboxes(container: HTMLElement) {
  return Array.from(container.querySelectorAll<HTMLInputElement>("input.ui-table-checkbox"));
}

describe("Table 行选择", () => {
  beforeEach(() => {
    (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    document.body.innerHTML = "";
  });

  it("每行一个复选框 + 表头全选框", async () => {
    const container = await mount(<Harness />);
    expect(checkboxes(container).length).toBe(rows.length + 1);
  });

  it("勾选单行回传该行的 key", async () => {
    const onChange = vi.fn();
    const container = await mount(<Harness onChange={onChange} />);
    const [, first] = checkboxes(container);

    await act(async () => {
      first.click();
    });

    expect(onChange).toHaveBeenCalledWith(["a"]);
  });

  it("表头全选与取消全选", async () => {
    const onChange = vi.fn();
    const container = await mount(<Harness onChange={onChange} />);
    const [header] = checkboxes(container);

    await act(async () => {
      header.click();
    });
    expect(onChange).toHaveBeenLastCalledWith(["a", "b", "c"]);

    await act(async () => {
      header.click();
    });
    expect(onChange).toHaveBeenLastCalledWith([]);
  });
});
