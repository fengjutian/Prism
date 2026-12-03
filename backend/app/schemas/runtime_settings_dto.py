"""运行时配置接口的请求 / 响应模型。

**列表里没有值**：只有 `has_value`（有没有租户级覆盖）与 `source`（当前生效值
来自哪一层）。理由与 `services/model_providers/local_catalog.py` 的 `has_key`
一致——密文落库，就不该有接口把明文原样吐出来。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class RuntimeSettingItem(BaseModel):
    """白名单里的一个键 + 它的存储状态。**不含值**。"""

    key: str
    label: str
    description: str
    # int / float / bool / str —— 决定界面用哪种输入框
    value_type: str
    minimum: float | None = None
    maximum: float | None = None
    # 当前租户有没有覆盖这个键
    has_value: bool
    # 当前生效值来自哪一层：tenant（界面改的）/ env（运维显式设的环境变量）/ default
    source: str
    updated_by: str | None = None
    updated_at: datetime | None = None
    created_at: datetime | None = None


class RuntimeSettingsRead(BaseModel):
    """白名单全量 + 每个键的存储状态。"""

    enabled: bool
    items: list[RuntimeSettingItem]


class RuntimeSettingEffectiveItem(BaseModel):
    """一个键当前**实际生效**的值。"""

    key: str
    value: Any
    source: str


class RuntimeSettingsEffectiveRead(BaseModel):
    """全部白名单键当前生效的值。"""

    items: list[RuntimeSettingEffectiveItem]


class RuntimeSettingUpdate(BaseModel):
    """写入一个租户级覆盖。

    类型必须与白名单里声明的一致（整数字段不接受字符串、布尔字段不接受 1），
    具体校验在服务层做——那里才知道这个键到底是哪种类型。
    """

    value: int | float | bool | str = Field(...)
