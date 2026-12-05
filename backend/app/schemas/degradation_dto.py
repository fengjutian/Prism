"""降级登记表的响应结构。

四态而不是布尔：`degraded`（装了但坏了）、`disabled`（刻意关掉）、
`unknown`（探测失败）与 `available` 是四件不同的事，
用 `available: false` 一个字段会把它们糊成同一种「不行」。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class CapabilityRead(BaseModel):
    """一项可选能力的当前状态。"""

    id: str
    area: str
    label: str
    status: Literal["available", "degraded", "disabled", "unknown"]
    # 降级原因：`available` 时是引擎名之类的补充信息，可为空串
    reason: str
    # 恢复方式：命令或配置项，不自动执行
    fix: str
    # 降级实现的代码位置
    location: str


class DegradationReportRead(BaseModel):
    """一次快照。"""

    generated_at: datetime
    summary: dict[str, int]
    capabilities: list[CapabilityRead]
