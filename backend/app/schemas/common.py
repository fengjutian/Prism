from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BeforeValidator


def _assume_utc(value: object) -> object:
    """SQLite 不保存时区，读回来是 naive datetime，这里显式补上 UTC。

    否则接口会输出 "2026-11-22T12:20:06"（真实含义是 UTC），
    前端按本地时区解析就会整体偏 8 小时。
    """
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


UtcDatetime = Annotated[datetime, BeforeValidator(_assume_utc)]

# 数据级别（V0.5）。固定四级有序枚举，跨接口复用同一个类型：
# 前端据此渲染徽标，后端据此做 422 校验（非法值不进库）。
# 见 docs/features/governance/information-confidentiality.md §4。
SensitivityLevel = Literal["L1", "L2", "L3", "L4"]
