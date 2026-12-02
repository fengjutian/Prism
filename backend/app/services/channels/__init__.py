"""多渠道网关：平台无关的会话层 + 各平台适配器。

- `core`：外部用户 ↔ 会话；Agent 调用；
- `adapters/`：钉钉 / 企业微信 / 微信公众号的验签、解密与投递；
- `config`：渠道凭据的 AES-GCM 加密与脱敏；
- `webhook`：公开回调入口（去重、限流、后台处理）。
"""

from __future__ import annotations

from app.services.channels.core import (
    DEFAULT_CHANNEL,
    handle_inbound,
    session_channel_name,
)

__all__ = ["DEFAULT_CHANNEL", "handle_inbound", "session_channel_name"]
