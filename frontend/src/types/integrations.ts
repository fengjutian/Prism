/* ------------------------------------------------------------------------- */
/* 连接器（Connector）                                                        */
/* ------------------------------------------------------------------------- */

export interface ConnectorCredentialField {
  key: string;
  label: string;
  field_type: string;
  required: boolean;
  placeholder: string;
}

/** 目录里的一条连接器元数据（不含任何凭据）。 */
export interface Connector {
  kind: string;
  name: string;
  description: string;
  category: string;
  auth_kind: string;
  doc_url: string;
  /** 去哪儿拿凭证（手动粘贴 token 的连接器需要；OAuth 连接器为空）。 */
  quick_auth_url: string;
  icon: string;
  credential_fields: ConnectorCredentialField[];
}

/** 一条已建立的连接。凭证永不出现在这里。 */
export interface ConnectorInstance {
  id: string;
  kind: string;
  name: string;
  scope: string;
  auth_kind: string;
  status: string;
  owner_user_id?: string | null;
  created_by: string;
  server_name: string;
  allowed_tools?: string[];
  allowed_agent_ids?: string[];
  expires_at?: string | null;
  last_checked_at?: string | null;
  created_at: string;
}

export interface ConnectorTestResult {
  ok: boolean;
  status: string;
  tool_count: number;
  error: string;
}

export interface ConnectorSyncResult {
  instance_id: string;
  server: string;
  registered: unknown[];
  skipped: string[];
}

/** 一条实例互联（Bridge）连接。`secret_ct` 永远不会出现在响应里。 */
export interface BridgeConnection {
  id: string;
  connection_id: string;
  name: string;
  peer_base_url: string;
  peer_instance_id: string;
  direction: string;
  status: string;
  last_error?: string | null;
  capabilities: string[];
  connected: boolean;
  /** 最近一次心跳的往返延迟；未连上或还没收到 pong 时为 null。 */
  latency_ms?: number | null;
  agent_prefix: string;
  created_at?: string | null;
  last_seen_at?: string | null;
}

/** 对端 Agent 在本地的投影。`id` 形如 `bridge:<connection_id>:<agent_id>`。 */
export interface BridgeAgent {
  id: string;
  remote_id: string;
  connection_id: string;
  connection_name: string;
  peer_instance_id: string;
  name: string;
  description?: string | null;
  model: string;
}

export interface BridgeAgentGroup {
  connection_id: string;
  connection_name: string;
  peer_instance_id: string;
  connected: boolean;
  agents: BridgeAgent[];
  error?: string | null;
}

export interface BridgeApprovalGroup {
  connection_id: string;
  connection_name: string;
  peer_instance_id: string;
  connected: boolean;
  /** 对端审批单的原始结构：字段随对端版本变化，前端按需取。 */
  approvals: Record<string, unknown>[];
  error?: string | null;
}

export interface BridgeTestResult {
  ok: boolean;
  connection_id: string;
  peer_instance_id: string;
  agents: number;
  detail: string;
}
