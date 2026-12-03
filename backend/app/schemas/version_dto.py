"""版本信息与更新检查的响应结构。"""

from __future__ import annotations

from pydantic import BaseModel


class VersionRead(BaseModel):
    """现在跑的这个版本的全部信息。"""

    version: str
    commit: str
    build_time: str
    api_version: str
    # env（构建期注入）/ git（源码形态读 git）/ default（都没有）
    source: str
    # WebSocket 网关开没开（部署属性）。前端据此决定聊天走 WS 还是 SSE——
    # SSE 始终是主通道，WS 只是可选通道。
    ws_enabled: bool = False


class UpdateCheckRead(BaseModel):
    """有没有新版本。

    `update_available=None` 表示**没查成**（未启用 / 外网不通 / 源没给版本号），
    这与「查了，确实没有更新」是两回事——所以用三态而不是布尔。
    """

    checked: bool
    update_available: bool | None
    current_version: str
    latest_version: str | None
    message: str
