import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import RunLogsPage from "./RunLogsPage";

const runLogs = vi.hoisted(() => vi.fn());
vi.mock("../../../api", () => ({api: {runLogs}}));
vi.mock("../../../stores/ui", () => ({useUi: () => undefined}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({language: "zh-CN", t: (key: string) => key}),
}));

it("单击日志行显示完整事件，关闭弹层后保留列表", async () => {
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
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <MemoryRouter>
          <RunLogsPage />
        </MemoryRouter>,
      ),
    );
    const row = host.querySelector<HTMLButtonElement>(".run-log-row")!;
    expect(row.textContent).not.toContain(event.run_id);
    await act(async () => row.click());
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
    expect(dialog.textContent).toContain(event.run_id);
    expect(dialog.textContent).toContain(event.id);
    expect(dialog.textContent).toContain("#101");
    expect(JSON.parse(dialog.querySelector("pre")!.textContent!)).toEqual(event.payload);
    expect(host.querySelector(".run-log-list pre")).toBeNull();
    await act(async () => dialog.querySelector<HTMLButtonElement>(".ui-modal-close")!.click());
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(host.querySelector(".run-log-row")).toBe(row);
    expect(runLogs).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
