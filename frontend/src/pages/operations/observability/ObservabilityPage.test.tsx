import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import type {Me, Run, RunEvent} from "../../../types";
import {useAuth} from "../../../stores/auth";
import {aggregateMcp, aggregateRuns} from "./observability";
import ObservabilityPage from "./ObservabilityPage";

const api = vi.hoisted(() => ({runs: vi.fn(), runLogs: vi.fn()}));
vi.mock("../../../api", async (original) => ({...(await original<typeof import("../../../api")>()), api}));
vi.mock("../../../preferences/Preferences", async () => {
  const {translatorFor} = await import("../../../preferences/translator");
  return {usePreferences: () => ({language: "en", t: translatorFor("en")})};
});
vi.mock("../../../features/chat/runs/RunCenter", () => ({
  Timeline: ({run}: {run: Run}) => <div>{run.id}</div>,
}));
const a = {
  id: "run_ok",
  status: "succeeded",
  started_at: "2026-01-01T00:00:00Z",
  finished_at: "2026-01-01T00:00:01Z",
  prompt_tokens: 0,
  completion_tokens: 0,
  tool_calls: 1,
  model: "a",
} as Run;
const b = {
  ...a,
  id: "run_bad",
  status: "failed",
  error_code: "timeout",
  finished_at: "invalid",
  prompt_tokens: null,
  model: "b",
};

it("excludes unfinished runs from success rate and never imputes missing usage", () => {
  const data = aggregateRuns([a, b, {...b, status: "running"}]);
  expect(data).toMatchObject({
    rate: 50,
    mean: 1000,
    timed: 1,
    failed: 1,
    tokens: 0,
    covered: 1,
    errors: [["timeout", 1]],
  });
  expect(aggregateRuns([b]).tokens).toBeNull();
  expect(aggregateRuns([]).rate).toBeNull();
  const history = Array.from({length: 9}, (_, i) => ({
    ...a,
    started_at: new Date(2026, 0, i + 1).toISOString(),
  }));
  const days = aggregateRuns(history.reverse()).days;
  expect(days).toHaveLength(7);
  expect(new Date(days[0][0]).getDate()).toBe(3);
});

it("ranks MCP failures across runs without counting unlabelled results", () => {
  const events = ["succeeded", "failed", "denied", "succeeded"].map(
    (status, i) =>
      ({
        type: "tool.result",
        id: String(i),
        seq: i + 1,
        created_at: a.started_at,
        run_id: String(i),
        payload: {tool: "echo", mcp_service: i === 3 ? undefined : "local", status, duration_ms: i * 10},
      }) as RunEvent,
  );
  expect(aggregateMcp(events)).toEqual([
    {server: "local", total: 2, failed: 1, rate: 50, mean: 5, p95: 10, count: 2},
  ]);
});

it("keeps run filtering available when MCP fails and refreshes both samples", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const previous = useAuth.getState().me;
  useAuth.setState({me: {key_id: "test", permissions: ["write:agents"]} as Me});
  api.runs.mockResolvedValue({items: [a, {...b, agent_id: "agent"}]});
  api.runLogs.mockRejectedValueOnce(new Error("private")).mockResolvedValue({items: []});
  async function click(label: string) {
    const button = Array.from(host.querySelectorAll("button")).find((el) => el.textContent === label);
    expect(button, label).toBeDefined();
    await act(async () => button?.click());
  }
  try {
    await act(async () => root.render(<ObservabilityPage />));
    const activeTab = () => host.querySelector('[role="tab"][aria-selected="true"]')?.textContent;
    expect(activeTab()).toBe("Operations dashboard");
    await click("Recent runs");
    await click("MCP health");
    expect(activeTab()).toBe("MCP health");
    expect(host.textContent).toContain("Could not load tool results");
    expect(host.textContent).not.toContain("private");
    expect(host.textContent).toContain("run_ok");
    await click("Run sample diagnostics");
    await click("timeout");
    expect(activeTab()).toBe("Run sample diagnostics");
    const drawer = document.querySelector<HTMLElement>(".ui-drawer-right")!;
    expect(drawer.textContent).not.toContain("run_ok");
    expect(drawer.textContent).toContain("run_bad");
    const run = Array.from(drawer.querySelectorAll("button")).find((el) => el.textContent === "run_bad")!;
    await act(async () => run.click());
    const trace = Array.from(document.querySelectorAll<HTMLElement>(".ui-drawer-right")).at(-1)!;
    expect(trace).not.toBe(drawer);
    expect(trace.querySelectorAll(".obs-effect-review")).toHaveLength(1);
    expect(trace.textContent).toContain("run_bad");
    await act(async () => trace.querySelector<HTMLElement>(".ui-drawer-close")!.click());
    expect(drawer.isConnected).toBe(true);
    await act(async () => drawer.querySelector<HTMLElement>(".ui-drawer-close")!.click());
    expect(activeTab()).toBe("Run sample diagnostics");
    await click("MCP health");
    await click("Refresh");
    expect(activeTab()).toBe("MCP health");
    expect(host.textContent).toContain("No identifiable MCP executions");
    expect(api.runs).toHaveBeenCalledTimes(2);
    expect(api.runLogs).toHaveBeenCalledTimes(2);
  } finally {
    await act(async () => root.unmount());
    useAuth.setState({me: previous});
    host.remove();
    vi.unstubAllGlobals();
  }
});
