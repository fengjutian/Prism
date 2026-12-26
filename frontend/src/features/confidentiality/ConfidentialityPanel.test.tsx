import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {ConfidentialityPanel, sensitivityColor} from "./ConfidentialityPanel";

const settings = {
  enabled: false,
  default_sensitivity: "L1",
  l4_download_enabled: false,
  levels: [],
  sources: {
    sensitivity_enabled: "default",
    default_sensitivity: "default",
    sensitivity_l4_download: "default",
  },
};
const report = {totals: {allow: 0, deny: 0}, by_level: [], by_destination: []};

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("数据分级面板", () => {
  it("渲染开关、级别定义与外发矩阵", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(api, "confidentialitySettings").mockResolvedValue(settings as never);
    vi.spyOn(api, "confidentialityFlowReport").mockResolvedValue(report as never);
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    const clickTab = async (label: string) => {
      const tab = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
        (el) => el.textContent === label,
      );
      expect(tab).toBeDefined();
      await act(async () => tab?.click());
    };
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <ConfidentialityPanel canManage onError={() => undefined} />
          </PreferencesProvider>,
        );
      });
      expect(host.querySelectorAll('[role="tab"]')).toHaveLength(5);
      expect(host.textContent).toContain("分级设置");
      expect(host.textContent).toContain("外发控制");
      expect(host.textContent).toContain("分级试跑");
      expect(host.textContent).toContain("流向报告");
      expect(host.textContent).toContain("启用数据分级");
      expect(host.textContent).toContain("级别定义");
      expect(host.textContent).toContain("数据留存");
      // 默认关闭这件事必须写在界面上，不能让用户以为已经生效。
      expect(host.textContent).toContain("默认关闭");
      await clickTab("外发控制");
      expect(host.textContent).toContain("外发目的地矩阵");
      await clickTab("流向报告");
      expect(host.textContent).toContain("数据流向");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("只读角色看到权限说明", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(api, "confidentialitySettings").mockResolvedValue(settings as never);
    vi.spyOn(api, "confidentialityFlowReport").mockResolvedValue(report as never);
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <ConfidentialityPanel canManage={false} onError={() => undefined} />
          </PreferencesProvider>,
        );
      });
      expect(host.innerHTML).toMatch(/id="tab-suggestion"[^>]*disabled/);
      expect(host.textContent).toContain("只能查看");
      expect(host.textContent).toContain("write:policy");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("级别颜色按严格程度递进", () => {
    expect(sensitivityColor("L4")).toBe("error");
    expect(sensitivityColor("L3")).toBe("warning");
    expect(sensitivityColor("L1")).toBe("default");
  });
});
