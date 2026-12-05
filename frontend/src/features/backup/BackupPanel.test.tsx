import {beforeEach, describe, expect, it, vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
import {PreferencesProvider} from "../../preferences/Preferences";
import {BackupPanel} from "./BackupPanel";

/**
 * 备份面板现在有两条主路径：
 * - 「下载 JSON 备份」→ 塞进响应体，人拿走；
 * - 「落盘备份」→ 写到存储后端，机器留存（自动备份的排期在这里只读展示）。
 *
 * 服务端渲染不跑 useEffect，所以这里钉住的是结构与文案：
 * 两条路径都还在、落盘区块没有把导入/恢复挤掉。
 */

function render(): string {
  return renderToStaticMarkup(
    <PreferencesProvider>
      <BackupPanel tenantId="default" onError={() => undefined} onRestored={() => undefined} />
    </PreferencesProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});

describe("备份与恢复面板", () => {
  it("导出与恢复两条老路径还在", () => {
    const html = render();
    expect(html).toContain("下载 JSON 备份");
    expect(html).toContain("恢复备份");
    expect(html).toContain("选择 JSON 备份文件");
  });

  it("落盘备份区块带出手动触发与执行记录", () => {
    const html = render();
    expect(html).toContain("落盘备份");
    expect(html).toContain("立即备份到存储");
    expect(html).toContain("执行记录");
    // 首帧还在取记录，表头是稳定契约（记录为空时表体显示加载态）。
    expect(html).toContain("位置 / 错误");
  });
});
