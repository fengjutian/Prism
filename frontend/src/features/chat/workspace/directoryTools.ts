import type {AgentCapabilityReadiness} from "../../../types";

/** 读写桌面端授权目录的工具名前缀。 */
const DIRECTORY_TOOL_PREFIXES = ["local_directory.", "workspace."];

function isDirectoryTool(name: string): boolean {
  return DIRECTORY_TOOL_PREFIXES.some((prefix) => name.startsWith(prefix));
}

export interface DirectoryToolAccess {
  /** Agent 有目录类工具（或未绑定工具=不限制），可以从输入框为它选择并授权工作目录。 */
  canAuthorize: boolean;
  /** 目录类工具当前真的可用：授权仍然有效且策略放行，可以展示工作目录。 */
  authorized: boolean;
}

export const NO_DIRECTORY_TOOL_ACCESS: DirectoryToolAccess = {canAuthorize: false, authorized: false};

/**
 * 从 Agent 的能力诊断里拆出两种状态。
 *
 * `available_tools` 已经过策略判定：授权失效、目录被换掉或策略拒绝时，目录类工具
 * 会落到 `denied_tools`。所以「能授权」看候选工具，「能展示/使用」看可用工具。
 */
export function directoryToolAccess(readiness: AgentCapabilityReadiness): DirectoryToolAccess {
  return {
    canAuthorize: [...readiness.available_tools, ...readiness.denied_tools].some(isDirectoryTool),
    authorized: readiness.available_tools.some(isDirectoryTool),
  };
}
