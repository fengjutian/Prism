import {beforeEach, describe, expect, it, vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
import {PreferencesProvider} from "../../preferences/Preferences";
import {GuardrailsPanel} from "./GuardrailsPanel";

function render(canManage = false): string {
  return renderToStaticMarkup(
    <PreferencesProvider>
      <GuardrailsPanel canManage={canManage} onError={() => undefined} />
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

describe("内容审核面板", () => {
  it("渲染策略与事件两个页签", () => {
    const html = render();
    expect(html).toContain("审核策略");
    expect(html).toContain("命中事件");
    expect(html).toContain("只记录规则名");
  });

  it("只读角色看到权限说明，且没有新建按钮", () => {
    const html = render(false);
    expect(html).toContain("只能查看策略");
    expect(html).not.toContain("新建策略");
  });
});
