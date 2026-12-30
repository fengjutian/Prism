import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {RunLogsDrawer} from "./RunLogsDrawer";
import {useUi} from "../../stores/ui";

const runLogs = vi.hoisted(() => vi.fn());
vi.mock("../../api", () => ({api: {runLogs}}));
vi.mock("../../preferences/Preferences", () => ({
  usePreferences: () => ({language: "zh-CN", t: (key: string) => key}),
}));

it("在右侧抽屉中按运行 ID 展示日志", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const event = {
    id: "event-101",
    run_id: "run_123456789012345678901234567890",
    type: "run.failed",
    seq: 101,
    created_at: "2026-01-01T00:00:00Z",
    payload: {error_code: "model_timeout"},
  };
  runLogs.mockResolvedValue({items: [event], total: 1});
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    useUi.setState({runLogLookup: event.run_id});
    await act(async () => root.render(<RunLogsDrawer />));
    const drawer = document.querySelector<HTMLElement>(".run-logs-drawer.ui-drawer-right")!;
    expect(drawer.querySelector(".ui-drawer-title")?.textContent).toBe("运行日志");
    expect(runLogs).toHaveBeenCalledWith(
      expect.objectContaining({runId: event.run_id, limit: 50, offset: 0}),
    );
    expect(drawer.querySelector(".run-log-row")?.textContent).toContain(event.type);
    expect(Array.from(drawer.querySelectorAll(".run-log-list-header span"), (el) => el.textContent)).toEqual([
      "序号",
      "事件",
      "运行 ID",
      "时间",
    ]);
    expect(drawer.querySelector(".run-log-row")?.firstElementChild?.textContent).toContain(`#${event.seq}`);
    await act(async () => drawer.querySelector<HTMLButtonElement>(".ui-drawer-close")!.click());
    expect(useUi.getState().runLogLookup).toBeNull();
    expect(document.querySelector(".run-logs-drawer")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    useUi.setState({runLogLookup: null});
    vi.unstubAllGlobals();
  }
});
