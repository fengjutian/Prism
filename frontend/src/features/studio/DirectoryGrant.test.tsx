import {act, useState} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {DirectoryGrant} from "./DirectoryGrant";

const {invoke, updateAgent, request} = vi.hoisted(() => ({
  invoke: vi.fn(),
  updateAgent: vi.fn(),
  request: vi.fn(),
}));
vi.mock("../../desktop/runtime", () => ({isTauri: () => true}));
vi.mock("../../preferences/Preferences", () => ({
  PreferencesProvider: ({children}: {children: React.ReactNode}) => children,
  usePreferences: () => ({t: (text: string) => text}),
}));
vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
vi.mock("@tauri-apps/api/core", () => ({invoke}));
vi.mock("../../api", async (original) => ({
  ...(await original<typeof import("../../api")>()),
  api: {updateAgent},
  request,
}));

function Panel() {
  const [revision, setRevision] = useState(0);
  return (
    <PreferencesProvider>
      <DirectoryGrant
        agentId="visio"
        canManage
        revision={revision}
        disabled={false}
        refresh={() => setRevision(revision + 1)}
      />
    </PreferencesProvider>
  );
}

it("自动补齐默认目录后刷新工具并展示实际路径", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  const state = {valid: true, default: true, path: "C:\\.prism", changed: false};
  request.mockResolvedValueOnce({...state, changed: true}).mockResolvedValueOnce(state);
  try {
    await act(async () => root.render(<Panel />));
    expect(request).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain(state.path);
    expect(host.textContent).toContain("默认目录");
    expect(host.textContent).toContain("更换目录");
    expect(invoke).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});

it("只在确认选择后刷新授权，失败保留原因，成功后重新检查", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  const invalid = {valid: false, default: false, path: "D:/missing", changed: false};
  request.mockResolvedValueOnce(invalid).mockResolvedValueOnce(invalid).mockResolvedValueOnce({
    valid: true,
    default: false,
    path: "D:/work",
    changed: false,
  });
  invoke.mockResolvedValueOnce(null).mockResolvedValue("D:/work");
  updateAgent.mockRejectedValueOnce(new Error("目录不可用")).mockResolvedValueOnce({});
  try {
    await act(async () => root.render(<Panel />));
    expect(host.textContent).toContain("授权已失效");
    const click = () => act(async () => host.querySelector("button")!.click());
    await click();
    expect(invoke).toHaveBeenCalledWith("choose_agent_work_directory", {agentId: "visio"});
    expect(updateAgent).not.toHaveBeenCalled();
    await click();
    expect(host.textContent).toContain("目录不可用");
    await click();
    expect(updateAgent).toHaveBeenCalledWith("visio", {refresh_local_directory_grant: true});
    expect(host.textContent).toContain("授权有效");
    expect(host.textContent).toContain("D:/work");
    expect(host.textContent).toContain("更换目录");
    expect(host.textContent).not.toContain("目录不可用");
  } finally {
    await act(async () => root.unmount());
  }
});
