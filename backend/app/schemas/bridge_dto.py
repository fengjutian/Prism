"""Bridge 相关的请求/响应模型。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class BridgeConnectionCreate(BaseModel):
    name: str = Field(default="", max_length=120)
    base_url: str = Field(min_length=1, max_length=500)
    # 对端管理员签发的一把 API Key。只在创建时提交，落库走 AES-256-GCM，
    # 之后任何读接口都不返回它。
    api_key: str = Field(min_length=1, max_length=500)


class BridgeConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    connection_id: str
    name: str
    peer_base_url: str
    peer_instance_id: str = ""
    direction: str
    status: str
    last_error: str | None = None
    # 对端在握手帧里声明的能力名。只收字符串：JSON 列里若是数字/对象，
    # 前端 `string[]` 的类型断言会静默失真，这里统一收敛成字符串。
    capabilities: list[str] = Field(default_factory=list)
    # 进程内的真实连接状态；status 是**持久化**的最后状态（进程重启后会滞后）。
    connected: bool = False
    # 最近一次心跳的往返延迟；没连上或还没收到 pong 时为 None。
    latency_ms: int | None = None
    # 远程 Agent 的 id 前缀：`bridge:{connection_id}:`。
    agent_prefix: str = ""
    created_at: datetime | None = None
    last_seen_at: datetime | None = None


class BridgeTestResult(BaseModel):
    ok: bool
    connection_id: str
    peer_instance_id: str = ""
    agents: int = 0
    detail: str = ""


class BridgeAgentRead(BaseModel):
    """对端 Agent 的本地投影。`id` 是 `bridge:{connection_id}:{agent_id}`。"""

    id: str
    remote_id: str
    connection_id: str
    connection_name: str
    peer_instance_id: str = ""
    name: str = ""
    description: str | None = None
    model: str = ""


class BridgeAgentGroup(BaseModel):
    connection_id: str
    connection_name: str
    peer_instance_id: str = ""
    connected: bool = False
    agents: list[BridgeAgentRead] = Field(default_factory=list)
    error: str | None = None


class BridgeApprovalGroup(BaseModel):
    """某条连接上「等待批准」的审批单。

    `approvals` 是**对端原始结构**的透传（字段会随对端版本变化），
    这里不再定义一遍字段，避免两侧 schema 漂移。
    """

    connection_id: str
    connection_name: str
    peer_instance_id: str = ""
    connected: bool = False
    approvals: list[dict] = Field(default_factory=list)
    error: str | None = None
