import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {request} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {BrowserSessionsPanel} from "./BrowserSessionsPanel";

vi.mock("../../api", async (original) => ({
  ...(await original<typeof import("../../api")>()),
  api: {browserSessions: async () => []},
  request: vi.fn(),
}));
vi.mock("./LiveBrowserPreview", () => ({LiveBrowserPreview: () => null}));

it.each([false, true])("shows the correct browser controls when enabled=%s", async (enabled) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const profile = "t-default-a-shared";
  const management = {
    enabled,
    writable: true,
    ready: enabled,
    headless: true,
    limit: 4,
    timeout: 10,
    environments: enabled ? [{profile, agent_id: null, saved: true}] : [],
    hosts: [],
    history: [],
  };
  vi.mocked(request).mockImplementation(async (path) =>
    path === "/browser/management" ? management : {profile},
  );
  const find = (label: string) =>
    Array.from(document.querySelectorAll("button")).find((b) => b.textContent === label);
  const onError = vi.fn();
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <BrowserSessionsPanel onError={onError} />
        </PreferencesProvider>,
      ),
    );
    expect(find("启动浏览器")?.disabled).toBe(!enabled);
    if (!enabled) {
      expect(host.textContent).toContain("BROWSER_ENABLED=true");
    } else {
      await act(async () => find("启动浏览器")?.click());
      await act(async () => find("启动并预览")?.click());
      expect(request).toHaveBeenCalledWith("/browser/sessions", {
        method: "POST",
        body: JSON.stringify({agent_id: null, url: null, headless: true}),
      });
    }
    expect(onError).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  }
});

it("reports a polling failure once until a request succeeds", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  vi.mocked(request).mockRejectedValue(new Error("down"));
  const onError = vi.fn();
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <BrowserSessionsPanel onError={onError} />
        </PreferencesProvider>,
      ),
    );
    expect(onError).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(onError).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  }
});

it("shows a loading state in history while management data loads", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const management = {
    enabled: true,
    writable: true,
    ready: true,
    headless: true,
    limit: 4,
    timeout: 10,
    environments: [],
    hosts: [],
    history: [],
  };
  let release: (value: unknown) => void = () => undefined;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  vi.mocked(request).mockImplementation(async (path) =>
    path === "/browser/management" ? gate : {profile: "t-default-a-shared"},
  );
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <BrowserSessionsPanel onError={vi.fn()} />
        </PreferencesProvider>,
      ),
    );
    const historyTab = Array.from(document.querySelectorAll<HTMLButtonElement>('[role="tab"]')).find((tab) =>
      tab.textContent?.includes("历史记录"),
    );
    expect(historyTab).not.toBeUndefined();
    await act(async () => historyTab?.click());
    expect(host.textContent).toContain("正在加载浏览器环境");
    expect(host.textContent).not.toContain("暂无已断开的会话");

    await act(async () => release(management));
    expect(host.textContent).not.toContain("正在加载浏览器环境");
    expect(host.textContent).toContain("暂无已断开的会话");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  }
});
