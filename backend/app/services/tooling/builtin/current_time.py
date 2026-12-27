"""内置工具 ``current_time``：带时区与星期的当前时间。

移植自 octop-harness 的同名工具（`builtin/tools/current_time.py`），保留它最关键
的一个判断：**星期必须由工具算好再给模型**。

模型自己从日期推星期是稳定出错的一类问题（星期几算错、时区换算错），而
「今天是不是周五」常常直接决定任务怎么做（排期、发布窗口、值班表）。所以输出里
同时给英文与中文星期，并明确要求以工具结果为准。

与原实现的差别只有返回形态：harness 返回一行字符串，我们返回 JSON 对象
（`text` 字段仍是那一行），因为平台的工具结果统一走 `json.dumps` 落库与旁路。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition
from app.services.tooling.core.output_schemas import output_schema_for

logger = logging.getLogger(__name__)

CURRENT_TIME_TOOL = "current_time"

_WEEKDAY_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_WEEKDAY_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

CURRENT_TIME_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "tz": {
            "type": "string",
            "maxLength": 64,
            "description": "可选 IANA 时区名，如 Asia/Shanghai、UTC；省略时用服务器本地时区。",
        }
    },
    "additionalProperties": False,
}

CURRENT_TIME_DESCRIPTION = (
    "获取当前时间，返回日期、时区偏移与星期（英文 + 中文）。"
    "涉及「今天几号」「周几」「现在几点」时用它，不要靠推算。"
)


def format_now(now: datetime) -> str:
    """渲染成 ``YYYY-MM-DD HH:MM:SS TZ (UTC±HHMM) Weekday (周X)``。"""
    index = now.weekday()
    weekday = f"{_WEEKDAY_EN[index]} ({_WEEKDAY_ZH[index]})"
    if now.tzinfo is None:
        return f"{now.strftime('%Y-%m-%d %H:%M:%S')} {weekday}"
    return f"{now.strftime('%Y-%m-%d %H:%M:%S %Z (UTC%z)')} {weekday}"


def run_current_time(arguments: dict[str, Any]) -> dict[str, Any]:
    """执行 ``current_time``。未知时区返回可读错误而不是抛异常。"""
    requested = str(arguments.get("tz") or "").strip() or None
    try:
        moment = datetime.now(ZoneInfo(requested)) if requested else datetime.now().astimezone()
    except (ZoneInfoNotFoundError, ValueError):
        return {
            "error": f"未知时区：{requested!r}",
            "hint": "传 IANA 名称，例如 Asia/Shanghai 或 UTC；也可以省略 tz 用服务器本地时区。",
        }
    offset = moment.strftime("%z")
    return {
        "text": format_now(moment),
        "date": moment.strftime("%Y-%m-%d"),
        "time": moment.strftime("%H:%M:%S"),
        "timezone": str(moment.tzinfo or ""),
        "utc_offset": f"{offset[:3]}:{offset[3:]}" if len(offset) == 5 else offset,
        "weekday_en": _WEEKDAY_EN[moment.weekday()],
        "weekday_zh": _WEEKDAY_ZH[moment.weekday()],
        # 模型经常把 UTC 与本地时间混着用；把二者都摊开，省掉一次换算。
        "utc": moment.astimezone(ZoneInfo("UTC")).isoformat(),
        "epoch_ms": int(moment.timestamp() * 1000),
        "hint": "涉及星期几时以 weekday_en / weekday_zh 为准，不要自行从日期推算。",
    }


def ensure_current_time_tool(db: Session) -> list[str]:
    """在当前租户注册 ``current_time``；已存在就不动。"""
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == CURRENT_TIME_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=CURRENT_TIME_TOOL,
            description=CURRENT_TIME_DESCRIPTION,
            input_schema=CURRENT_TIME_SCHEMA,
            output_schema=output_schema_for(CURRENT_TIME_TOOL),
            execution_type="builtin",
            enabled=True,
            read_only=True,
            timeout_seconds=10.0,
        )
    )
    db.flush()
    logger.info("已注册内置工具", extra={"fields": {"tools": [CURRENT_TIME_TOOL]}})
    return [CURRENT_TIME_TOOL]
