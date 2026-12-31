import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent} from "../../../types";
import {ExcelAccess} from "./ExcelAccess";

const mocks = vi.hoisted(() => ({
  invoke: vi.fn(),
  readiness: vi.fn(),
  update: vi.fn(),
  grant: vi.fn(),
  getAgent: vi.fn(),
  directory: vi.fn(),
}));
vi.mock("@tauri-apps/api/core", () => ({invoke: mocks.invoke}));
vi.mock("../../../desktop/runtime", async (original) => ({
  ...(await original<typeof import("../../../desktop/runtime")>()),
  isTauri: () => true,
}));
vi.mock("../../../api", async (original) => {
  const client = await original<typeof import("../../../api")>();
  return {
    ...client,
    request: mocks.directory,
    api: {
      ...client.api,
      agentCapabilityReadiness: mocks.readiness,
      updateAgent: mocks.update,
      agent: mocks.getAgent,
      changeToolAccess: mocks.grant,
    },
  };
});
it("reports missing task permissions without offering writes even to administrators", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const auth = useAuth.getState();
  const workspace = useWorkspace.getState();
  const agent = {
    id: "excel",
    name: "Excel 专家",
    tool_names: ["excel.create", "office.exec"],
    tool_scope: "allowlist",
    local_directory_access: "deny",
  } as Agent;
  useAuth.setState({me: {permissions: ["write:agents", "write:policy"]} as NonNullable<typeof auth.me>});
  useWorkspace.setState({agents: [agent]});
  let available: string[] = [];
  mocks.readiness.mockImplementation(async () => ({
    available_tools: available,
    denied_tools: ["excel.create"],
    unavailable_tools: ["office.exec", "excel.hide"],
    tool_issues: {"office.exec": "tool_not_found", "excel.hide": "tool_disabled"},
  }));
  mocks.directory.mockResolvedValue(true);
  function Panel() {
    const current = useWorkspace((s) => s.agents[0]);
    return <ExcelAccess agent={current} task="sales" />;
  }
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <Panel />
        </PreferencesProvider>,
      ),
    );
    expect(host.textContent).toContain("未注册");
    expect(host.textContent).toContain("目录编辑授权");
    expect(mocks.grant).not.toHaveBeenCalled();
    expect(host.textContent).toContain("?????");
    expect(host.textContent).toContain("excel.chart");
    expect(host.querySelector("button")).toBeNull();
    expect(mocks.invoke).not.toHaveBeenCalled();
    expect(mocks.update).not.toHaveBeenCalled();
    available = ["excel.create", "excel.chart"];
    await act(async () => {
      useWorkspace.setState({agents: [{...agent, local_directory_access: "edit"}]});
    });
    expect(host.textContent).toBe("");
  } finally {
    act(() => root.unmount());
    host.remove();
    useAuth.setState(auth);
    useWorkspace.setState(workspace);
    vi.unstubAllGlobals();
  }
});
