"""渠道管理接口的请求 / 响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator


class ChannelCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class ChannelUpdate(BaseModel):
    """PATCH 语义：只改发过来的字段；显式 null 一律拒绝。"""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    config: dict[str, Any] | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        for name in ("name", "config", "enabled"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} 不能显式设为 null")
        return self


class ChannelFieldRead(BaseModel):
    name: str
    label: str
    kind: str
    required: bool
    placeholder: str
    help: str


class ChannelKindRead(BaseModel):
    kind: str
    label: str
    description: str
    fields: list[ChannelFieldRead]


class ChannelRead(BaseModel):
    id: str
    agent_id: str
    kind: str
    name: str
    enabled: bool
    # 非敏感配置（例如钉钉 AppKey、企业 ID）；密码字段永远不在这里。
    config: dict[str, Any]
    # 已设置的密码字段名，供界面显示「已配置」。
    secrets_set: list[str]
    # 把这段路径拼到平台回调地址上：https://your-host/api/v1/channels/{id}/webhook
    webhook_path: str
    created_at: datetime
    updated_at: datetime


class ChannelEventRead(BaseModel):
    """最近一次回调的去重与投递结果（排障用，不含消息正文）。"""

    id: str
    event_id: str
    status: str
    conversation_id: str | None
    run_id: str | None
    error: str
    created_at: datetime
    updated_at: datetime


class ChannelProbeRequest(BaseModel):
    """保存前的连接检查。

    - 不带 `channel_id`：`config` 必须是完整配置；
    - 带 `channel_id`：空白密码字段复用该渠道已保存的密文。
    """

    kind: str = Field(min_length=1, max_length=20)
    config: dict[str, Any] = Field(default_factory=dict)
    channel_id: str | None = Field(default=None, max_length=36)


class ChannelProbeResult(BaseModel):
    ok: bool
    detail: str
    latency_ms: int


class ChannelPushRequest(BaseModel):
    """主动推送：不跑 Agent，直接把一段文本发给外部用户。"""

    external_user_id: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=30000)


class BotCreatorProviderRead(BaseModel):
    platform: str
    label: str
    qr_available: bool
    manual_required: bool
    setup_url: str
    steps: list[str] = []


class BotCreatorSessionCreate(BaseModel):
    platform: str = Field(default="feishu", max_length=20)


class BotCreatorSessionRead(BaseModel):
    id: str
    platform: str
    status: str
    qr_url: str = ""
    expire_in: int = 0
    error: str = ""
    app_id: str = ""
    has_app_secret: bool = False
    channel_id: str = ""
    events: list[str] = []
    setup_url: str = ""
    steps: list[str] = []


class BotCreatorComplete(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    encrypt_key: str = ""
    verification_token: str = ""
    app_id: str = ""
    app_secret: str = ""
