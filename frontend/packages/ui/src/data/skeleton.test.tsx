import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it} from "vitest";
import {List} from "./list";
import {Table} from "./table";
import {Skeleton} from "./skeleton";

/**
 * 骨架屏：`Skeleton` 只是占位块；`Table loading="skeleton"` 要在首屏渲染占位行，
 * 而不是转圈 —— 这样数据到达时版面不跳。
 */

let root: Root | null = null;

async function mount(ui: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(ui);
  });
  return container;
}

const columns = [
  {title: "名称", dataIndex: "name"},
  {title: "状态", dataIndex: "status"},
];

describe("Skeleton", () => {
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

  it("渲染占位块，且对读屏隐藏", async () => {
    const container = await mount(<Skeleton width={120} height={16} />);
    const node = container.querySelector(".ui-skeleton");
    expect(node).not.toBeNull();
    expect(node?.getAttribute("aria-hidden")).toBe("true");
  });

  it("Table loading=skeleton 渲染 5 行占位而不是转圈", async () => {
    const container = await mount(
      <Table columns={columns} dataSource={[]} rowKey="name" loading="skeleton" />,
    );
    const rows = container.querySelectorAll(".ui-table-skeleton-row");
    expect(rows.length).toBe(5);
    // 每行两列 → 10 个占位块
    expect(container.querySelectorAll(".ui-skeleton").length).toBe(10);
    expect(container.querySelector(".ui-spin")).toBeNull();
  });

  it("Table loading=true 仍然是转圈", async () => {
    const container = await mount(<Table columns={columns} dataSource={[]} rowKey="name" loading />);
    expect(container.querySelector(".ui-spin")).not.toBeNull();
    expect(container.querySelector(".ui-table-skeleton")).toBeNull();
  });

  it("List loading=skeleton 渲染 4 行占位", async () => {
    const container = await mount(
      <List dataSource={[]} renderItem={(item: string) => <span>{item}</span>} loading="skeleton" />,
    );
    expect(container.querySelectorAll(".ui-list-skeleton-row").length).toBe(4);
    expect(container.querySelector(".ui-spin")).toBeNull();
  });
});
