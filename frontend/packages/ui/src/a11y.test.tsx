import {renderToStaticMarkup} from "react-dom/server";
import {expect, it} from "vitest";
import {Table} from "./data/table";
import {Card} from "./layout/card";

it("marks loading cards and tables as busy", () => {
  const cards = renderToStaticMarkup(
    <Card loading>
      <p>Content</p>
    </Card>,
  );
  expect(cards).toContain('aria-busy="true"');

  const tables = renderToStaticMarkup(
    <Table loading rowKey="id" columns={[{title: "Name", dataIndex: "name", key: "name"}]} dataSource={[]} />,
  );
  expect(tables).toContain('aria-busy="true"');
});
