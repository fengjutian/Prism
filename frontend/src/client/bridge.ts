import type {
  Agent,
  BridgeAgentGroup,
  BridgeApprovalGroup,
  BridgeConnection,
  BridgeTestResult,
} from "../types";
import {request} from "./transport";

export const bridgeApi = {
  /**
   * 实例互联（Bridge）。配对密钥只在建连时提交一次，读接口永远不返回它。
   * 远程 Agent / 审批都从本机 API 转发，浏览器不会直连对端。
   */
  bridgeConnections: () => request<BridgeConnection[]>("/bridge/connections"),
  createBridgeConnection: (data: {name: string; base_url: string; api_key: string}) =>
    request<BridgeConnection>("/bridge/connections", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  deleteBridgeConnection: (connectionId: string) =>
    request<void>(`/bridge/connections/${encodeURIComponent(connectionId)}`, {method: "DELETE"}),
  testBridgeConnection: (connectionId: string) =>
    request<BridgeTestResult>(`/bridge/connections/${encodeURIComponent(connectionId)}/test`, {
      method: "POST",
    }),
  bridgeAgents: () => request<BridgeAgentGroup[]>("/bridge/agents"),
  bridgeApprovals: (status = "pending") =>
    request<BridgeApprovalGroup[]>(`/bridge/approvals?status=${encodeURIComponent(status)}`),
  decideBridgeApproval: (
    connectionId: string,
    approvalId: string,
    action: "approve" | "reject" | "answer",
    payload?: {reason?: string; answers?: {question: string; answer: string}[]},
  ) =>
    request<unknown>(
      `/bridge/connections/${encodeURIComponent(connectionId)}/approvals/${encodeURIComponent(approvalId)}/${action}`,
      {method: "POST", body: JSON.stringify(payload ?? {})},
    ),
};
