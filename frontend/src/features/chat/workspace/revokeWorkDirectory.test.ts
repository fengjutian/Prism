import {beforeEach, expect, it, vi} from "vitest";
import {revokeWorkDirectory} from "./revokeWorkDirectory";

const {invoke, updateAgent, agent, agentCapabilityReadiness} = vi.hoisted(() => ({
  invoke: vi.fn(),
  updateAgent: vi.fn(),
  agent: vi.fn(),
  agentCapabilityReadiness: vi.fn(),
}));
vi.mock("@tauri-apps/api/core", () => ({invoke}));
vi.mock("../../../api", () => ({api: {updateAgent, agent, agentCapabilityReadiness}}));

beforeEach(() => {
  vi.resetAllMocks();
  invoke.mockResolvedValue(null);
  updateAgent.mockResolvedValue({id: "a", local_directory_access: "deny"});
  agent.mockResolvedValue({id: "a", local_directory_access: "deny"});
  agentCapabilityReadiness.mockResolvedValue({available_tools: [], denied_tools: ["local_directory.list"]});
});

it("只撤销指定 Agent 并回读桌面路径、权限和工具状态", async () => {
  await expect(revokeWorkDirectory("a")).resolves.toMatchObject({local_directory_access: "deny"});
  expect(invoke).toHaveBeenNthCalledWith(1, "remove_agent_work_directory", {agentId: "a"});
  expect(invoke).toHaveBeenNthCalledWith(2, "get_agent_work_directory", {agentId: "a"});
  expect(updateAgent).toHaveBeenCalledWith("a", {local_directory_access: "deny"});
  expect(agent).toHaveBeenCalledWith("a");
  expect(agentCapabilityReadiness).toHaveBeenCalledWith("a");
});

it("桌面写入失败时仍请求后端撤销", async () => {
  invoke.mockRejectedValueOnce(new Error("desktop"));
  await expect(revokeWorkDirectory("a")).rejects.toThrow("desktop");
  expect(updateAgent).toHaveBeenCalled();
});

it("后端拒绝时仍清除桌面配置", async () => {
  updateAgent.mockRejectedValueOnce(new Error("denied"));
  await expect(revokeWorkDirectory("a")).rejects.toThrow("denied");
  expect(invoke).toHaveBeenCalledWith("remove_agent_work_directory", {agentId: "a"});
});

it("桌面仍有路径时不能确认撤销", async () => {
  invoke.mockResolvedValueOnce(undefined).mockResolvedValueOnce("C:/Desktop");
  await expect(revokeWorkDirectory("a")).rejects.toThrow("验证");
});

it("回读仍为只读时不能确认撤销", async () => {
  agent.mockResolvedValue({id: "a", local_directory_access: "read"});
  await expect(revokeWorkDirectory("a")).rejects.toThrow("验证");
});

it.each(["workspace.check_links", "local_directory.read"])(
  "目录工具 %s 仍可用时不能确认撤销",
  async (tool) => {
    agentCapabilityReadiness.mockResolvedValue({available_tools: [tool], denied_tools: []});
    await expect(revokeWorkDirectory("a")).rejects.toThrow("验证");
  },
);

it("无法核验时不报成功", async () => {
  agentCapabilityReadiness.mockRejectedValue(new Error("offline"));
  await expect(revokeWorkDirectory("a")).rejects.toThrow("offline");
});
