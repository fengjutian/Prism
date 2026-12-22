import {isTauri} from "../../desktop/runtime";

export async function prepareDirectoryAccess(
  agentId: string,
  current: string | null | undefined,
  next: "deny" | "read" | "edit",
) {
  if (next === "deny" || current === next || !isTauri()) return true;
  const {invoke} = await import("@tauri-apps/api/core");
  const path = await invoke<string | null>("choose_agent_work_directory", {agentId});
  return Boolean(path);
}
