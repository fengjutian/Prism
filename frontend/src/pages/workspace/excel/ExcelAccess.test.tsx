import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent} from "../../../types";
import {ExcelAccess, excelGroups} from "./ExcelAccess";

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
it("contains the 34 unique Excel operations plus delivery and optional collaboration", () => {
  const names = excelGroups.flat();
  expect(new Set(names).size).toBe(38);
  expect(excelGroups.at(-1)).toEqual(["agent_list", "spawn_subagent", "spawn_subagents"]);
  expect(names.filter((name) => name.startsWith("excel."))).toHaveLength(34);
  expect(names).not.toContain("office.exec");
});
it("checks the chosen task, preserves selections on cancel and grants only confirmed missing tools", async () => {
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
  const updated = {...agent, local_directory_access: "edit"} as Agent;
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
  mocks.invoke.mockResolvedValueOnce(null).mockResolvedValueOnce("C:/Reports");
  mocks.update.mockResolvedValue(updated);
  mocks.grant.mockImplementation(async () => {
    available = ["excel.create", "excel.chart"];
    return available;
  });
  mocks.getAgent.mockResolvedValue(updated);
  function Panel() {
    const current = useWorkspace((s) => s.agents[0]);
    return <ExcelAccess agent={current} task="sales" />;
  }
  async function click(label: string) {
    const button = Array.from(document.querySelectorAll("button")).find((b) =>
      b.textContent?.trim().startsWith(label),
    );
    expect(button, label).toBeTruthy();
    await act(async () => button?.click());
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
    await click("选择目录并授予编辑权限");
    expect(mocks.update).not.toHaveBeenCalled();
    await click("选择目录并授予编辑权限");
    expect(mocks.update).toHaveBeenCalledWith("excel", {
      local_directory_access: "edit",
      refresh_local_directory_grant: true,
    });
    available = ["excel.create"];
    await click("重新检查");
    expect(host.textContent).toContain("excel.chart");
    await click("管理 Excel 工具");
    await click("图表与透视汇总");
    expect(mocks.grant).not.toHaveBeenCalled();
    await click("确认绑定并授权");
    expect(mocks.grant).toHaveBeenCalledWith("excel", excelGroups[1], "allow");
    expect(host.textContent).toContain("可用工具");
    expect(host.textContent).toContain("复检后仍不可用");
    expect(host.textContent).toContain("excel.pivot");
  } finally {
    act(() => root.unmount());
    host.remove();
    useAuth.setState(auth);
    useWorkspace.setState(workspace);
    vi.unstubAllGlobals();
  }
});
