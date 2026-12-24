import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {api} from "../../api";
import {StudioToolAccess} from "./StudioToolAccess";

it("confirms a single agent rule and shows the effective policy after refresh", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const create = vi.spyOn(api, "changeToolAccess").mockResolvedValue(["shell.exec"]);
  const refresh = vi.fn();
  const saveShell = vi.spyOn(api, "saveShellSettings").mockResolvedValue(undefined);
  const tool = {
    name: "shell.exec",
    enabled: true,
    allowed: false,
    description: "shell",
    execution_type: "builtin",
    reason: "",
    policy_blocked: false,
    shell_mode: "isolated" as "isolated" | "local" | "native",
  };
  const render = async (writable: boolean, allowed = false, id = "a") =>
    act(async () => {
      root.render(
        <PreferencesProvider>
          <StudioToolAccess
            key={id}
            agent={{name: "Demo", id}}
            writable={writable}
            refresh={refresh}
            snapshot={{
              agentId: id,
              loading: false,
              error: "",
              items: [
                {...tool, allowed},
                {...tool, name: "off", enabled: false, shell_mode: null},
              ],
            }}
          />
        </PreferencesProvider>,
      );
    });
  const buttons = (name: string) =>
    Array.from(host.querySelectorAll("button")).filter((b) => b.textContent === name);
  try {
    tool.policy_blocked = true;
    tool.reason = "blocked";
    await render(true);
    expect(buttons("授权")).toHaveLength(0);
    expect(host.textContent).toContain("workspace.preview.start");
    tool.policy_blocked = false;
    tool.reason = "";
    await render(false);
    expect(buttons("授权")).toHaveLength(0);
    expect(buttons("确认保存模式")).toHaveLength(0);
    await render(true);
    expect(buttons("授权")).toHaveLength(1);
    await act(async () => buttons("授权")[0].click());
    expect(create).not.toHaveBeenCalled();
    await render(true, false, "b");
    expect(buttons("确认授权")).toHaveLength(0);
    await act(async () => buttons("授权")[0].click());
    await act(async () => buttons("确认授权")[0].click());
    expect(create).toHaveBeenCalledWith("b", ["shell.exec"], "allow");
    expect(refresh).toHaveBeenCalledOnce();
    await render(true, false, "b");
    expect(host.textContent).toContain("权限变更未生效");
    await render(true, true, "b");
    expect(buttons("拒绝")).toHaveLength(1);
    expect(host.textContent).not.toContain("权限变更未生效");
    await act(async () => buttons("确认保存模式")[0].click());
    expect(saveShell).toHaveBeenCalledWith("b", "isolated", "node");
    tool.shell_mode = "local";
    await render(true, true, "c");
    expect(host.textContent).toContain("工作目录以外");
    await act(async () => buttons("保存并测试")[0].click());
    expect(saveShell).toHaveBeenCalledWith("c", "local", "node");
    expect(host.textContent).toContain("本机启动测试通过，工具已放行");
    await render(true, false, "c");
    expect(host.textContent).toContain("请点击「授权」");
    tool.shell_mode = "native";
    await render(true, true, "d");
    expect(host.textContent).toContain("系统沙箱限制网络");
    await act(async () => buttons("保存并测试")[0].click());
    expect(saveShell).toHaveBeenCalledWith("d", "native", "node");
    expect(create).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
