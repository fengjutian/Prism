import {act} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {DataTable} from "./data/dataTable";
import {DatePicker} from "./form/date";
import {enUS, UiLocaleProvider} from "./internal/locale";
import {CommandMenu} from "./overlay/popover";

it("uses the UI locale for component placeholder defaults", () => {
  const table = renderToStaticMarkup(<DataTable dataSource={[]} columns={[]} rowKey="id" />);
  expect(table).toContain('placeholder="搜索"');

  const date = renderToStaticMarkup(<DatePicker />);
  expect(date).toContain("选择日期");
});

it("uses the UI locale for command menu defaults", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () => {
      root.render(<CommandMenu commands={[]} defaultOpen />);
    });
    expect(document.querySelector<HTMLInputElement>(".ui-command-menu input")?.placeholder).toBe("输入命令…");
    expect(document.querySelector(".ui-command-empty")?.textContent).toBe("没有匹配的命令");

    await act(async () => {
      root.render(
        <UiLocaleProvider locale={enUS}>
          <CommandMenu commands={[]} defaultOpen />
        </UiLocaleProvider>,
      );
    });
    expect(document.querySelector<HTMLInputElement>(".ui-command-menu input")?.placeholder).toBe(
      "Type a command…",
    );
    expect(document.querySelector(".ui-command-empty")?.textContent).toBe("No commands found");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
