import {renderToStaticMarkup} from "react-dom/server";
import {expect, it} from "vitest";
import {DataTable} from "./data/dataTable";
import {DatePicker} from "./form/date";
import {enUS, UiLocaleProvider} from "./internal/locale";
import {CommandMenu} from "./overlay/popover";

it("uses the UI locale for component placeholder defaults", () => {
  const table = renderToStaticMarkup(<DataTable dataSource={[]} columns={[]} rowKey="id" />);
  expect(table).toContain('placeholder="搜索"');

  const date = renderToStaticMarkup(<DatePicker />);
  expect(date).toContain("选择日期");

  const command = renderToStaticMarkup(<CommandMenu commands={[]} />);
  expect(command).toContain('placeholder="输入命令…"');
  expect(command).toContain("没有匹配的命令");

  const english = renderToStaticMarkup(
    <UiLocaleProvider locale={enUS}>
      <CommandMenu commands={[]} />
    </UiLocaleProvider>,
  );
  expect(english).toContain('placeholder="Type a command…"');
});
