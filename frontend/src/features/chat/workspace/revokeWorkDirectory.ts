import {api} from "../../../api";
import {directoryToolAccess} from "./directoryTools";

export async function revokeWorkDirectory(agentId: string) {
  // 桌面桥接异常时仍要撤销后端权限，反之亦然。
  const desktop = import("@tauri-apps/api/core");
  const writes = await Promise.allSettled([
    desktop.then(({invoke}) => invoke("remove_agent_work_directory", {agentId})),
    api.updateAgent(agentId, {local_directory_access: "deny"}),
  ]);
  const [path, agent, report] = await Promise.all([
    desktop.then(({invoke}) => invoke<string | null>("get_agent_work_directory", {agentId})),
    api.agent(agentId),
    api.agentCapabilityReadiness(agentId),
  ]);
  for (const write of writes) {
    if (write.status === "rejected") throw write.reason;
  }
  if (
    path !== null ||
    agent.id !== agentId ||
    agent.local_directory_access !== "deny" ||
    directoryToolAccess(report).authorized
  ) {
    throw new Error("工作目录撤销未通过验证，请重试。");
  }
  return agent;
}
