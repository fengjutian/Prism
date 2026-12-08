import {beforeEach, describe, expect, it, vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
import {PreferencesProvider} from "../../preferences/Preferences";
import {ConfidentialityPanel, sensitivityColor} from "./ConfidentialityPanel";

function render(canManage = false): string {
  return renderToStaticMarkup(
    <PreferencesProvider>
      <ConfidentialityPanel canManage={canManage} onError={() => undefined} />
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

describe("数据分级面板", () => {
  it("渲染开关、级别定义与外发矩阵", () => {
    const html = render(true);
    expect(html.match(/role="tab"/g)).toHaveLength(5);
    expect(html).toContain("分级设置");
    expect(html).toContain("外发控制");
    expect(html).toContain("分级试跑");
    expect(html).toContain("流向报告");
    expect(html).toContain("启用数据分级");
    expect(html).toContain("级别定义");
    expect(html).toContain("外发目的地矩阵");
    expect(html).toContain("数据流向");
    expect(html).toContain("数据留存");
    // 默认关闭这件事必须写在界面上，不能让用户以为已经生效。
    expect(html).toContain("默认关闭");
  });

  it("只读角色看到权限说明", () => {
    const html = render(false);
    expect(html).toMatch(/id="tab-suggestion"[^>]*disabled/);
    expect(html).toContain("只能查看");
    expect(html).toContain("write:policy");
  });

  it("级别颜色按严格程度递进", () => {
    expect(sensitivityColor("L4")).toBe("error");
    expect(sensitivityColor("L3")).toBe("warning");
    expect(sensitivityColor("L1")).toBe("default");
  });
});
