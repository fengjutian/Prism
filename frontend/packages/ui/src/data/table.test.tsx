import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it} from "vitest";
import {Table} from "./table";

/**
 * 表头排序：点击在 升序 → 降序 → 原始顺序 之间循环，且只影响自己这一列。
 */

let root: Root | null = null;

const rows = [
  {name: "b", count: 2},
  {name: "a", count: 3},
  {name: "c", count: 1},
];

const columns = [
  {title: "名称", dataIndex: "name", sorter: true},
  {title: "数量", dataIndex: "count"},
  {title: "备注", dataIndex: "name", key: "note"},
];

async function mountTable() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<Table columns={columns} dataSource={rows} rowKey="name" />);
  });
  return container;
}

function firstColumn(container: HTMLElement) {
  return Array.from(container.querySelectorAll("tbody tr td:first-child")).map((cell) => cell.textContent);
}

function clickHeader(container: HTMLElement, label: string) {
  const button = Array.from(container.querySelectorAll("button.ui-table-sort")).find((item) =>
    item.textContent?.includes(label),
  );
  if (!button) throw new Error(`sortable header not found: ${label}`);
  (button as HTMLButtonElement).click();
}

describe("Table 排序", () => {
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

  it("只有带 sorter 的列渲染排序按钮", async () => {
    const container = await mountTable();
    const buttons = container.querySelectorAll("button.ui-table-sort");
    expect(buttons.length).toBe(1);
    expect(buttons[0].textContent).toContain("名称");
  });

  it("点击表头在 升序 → 降序 → 原始顺序 之间循环", async () => {
    const container = await mountTable();
    expect(firstColumn(container)).toEqual(["b", "a", "c"]);

    await act(async () => {
      clickHeader(container, "名称");
    });
    expect(firstColumn(container)).toEqual(["a", "b", "c"]);

    await act(async () => {
      clickHeader(container, "名称");
    });
    expect(firstColumn(container)).toEqual(["c", "b", "a"]);

    await act(async () => {
      clickHeader(container, "名称");
    });
    expect(firstColumn(container)).toEqual(["b", "a", "c"]);
  });

  it("排序时把 aria-sort 同步到表头", async () => {
    const container = await mountTable();
    await act(async () => {
      clickHeader(container, "名称");
    });
    const th = container.querySelector("th");
    expect(th?.getAttribute("aria-sort")).toBe("ascending");
  });
});
