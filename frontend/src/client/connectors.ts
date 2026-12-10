import type {Connector, ConnectorInstance, ConnectorTestResult, ConnectorSyncResult} from "../types";
import {request} from "./transport";

export const connectorsApi = {
  /* ---- 连接器（Connector） ---- */
  /** 连接器目录：随后端版本发布，前端据此渲染卡片与凭证表单。 */
  listConnectors: () => request<{connectors: Connector[]}>("/connectors/catalog").then((r) => r.connectors),
  /** 当前可见的连接：自己的 personal + 本租户的 tenant。 */
  listConnectorInstances: () =>
    request<{instances: ConnectorInstance[]}>("/connector-instances").then((r) => r.instances),
  createConnectorInstance: (data: {
    kind: string;
    name: string;
    scope: string;
    credentials: Record<string, string>;
  }) =>
    request<ConnectorInstance>("/connector-instances", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  updateConnectorAccess: (instanceId: string, data: {allowed_tools: string[]; allowed_agent_ids: string[]}) =>
    request<ConnectorInstance>(`/connector-instances/${encodeURIComponent(instanceId)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteConnectorInstance: (instanceId: string) =>
    request<void>(`/connector-instances/${instanceId}`, {method: "DELETE"}),
  testConnectorInstance: (instanceId: string) =>
    request<ConnectorTestResult>(`/connector-instances/${instanceId}/test`, {method: "POST"}),
  syncConnectorTools: (instanceId: string) =>
    request<ConnectorSyncResult>(`/connector-instances/${instanceId}/sync-tools`, {method: "POST"}),
  /**
   * OAuth 授权地址。
   *
   * 用 `as_json=true` 而不是直接 302：浏览器导航带不了 Authorization 头，
   * 所以先带凭据取 URL，再由调用方 `window.location.assign`。
   */
  startConnectorOAuth: (kind: string, instanceId: string) =>
    request<{url: string; state: string}>(
      `/connectors/${kind}/oauth/start?as_json=true&instance_id=${encodeURIComponent(instanceId)}`,
    ),
};
