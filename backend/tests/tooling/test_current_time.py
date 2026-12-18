"""`current_time`：移植自 octop-harness 的时间工具。

关键断言不是「能返回时间」，而是**星期由平台算好**——模型自己推算星期是稳定
出错的一类问题，输出里必须同时有英文与中文星期，且未知时区要返回可读错误
而不是抛异常（否则一次手滑的 tz 会浪费一整轮）。
"""

from __future__ import annotations

from datetime import datetime

from app.db.session import SessionLocal
from app.services.tooling.builtin.current_time import (
    CURRENT_TIME_TOOL,
    ensure_current_time_tool,
    format_now,
    run_current_time,
)
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS


def test_format_includes_bilingual_weekday():
    # 2026-03-06 是周五
    text = format_now(datetime(2026, 3, 6, 9, 30, 0))
    assert "2026-03-06 09:30:00" in text
    assert "Friday" in text
    assert "周五" in text


def test_requested_timezone_is_honoured():
    result = run_current_time({"tz": "Asia/Shanghai"})

    assert result["timezone"] == "Asia/Shanghai"
    assert result["utc_offset"] == "+08:00"
    assert result["weekday_en"] == result["text"].split()[-2]
    assert result["date"] in result["text"]


def test_unknown_timezone_returns_error_not_exception():
    result = run_current_time({"tz": "Mars/Olympus"})

    assert "error" in result
    assert "Asia/Shanghai" in result["hint"]


def test_default_timezone_omits_tz_argument():
    result = run_current_time({})

    assert result["text"]
    assert result["epoch_ms"] > 0
    assert result["weekday_zh"].startswith("周")


def test_ensure_registers_once(client):
    with SessionLocal() as db:
        assert ensure_current_time_tool(db) == [CURRENT_TIME_TOOL]
        db.commit()

    with SessionLocal() as db:
        assert ensure_current_time_tool(db) == []


def test_current_time_is_default_allowed():
    assert CURRENT_TIME_TOOL in DEFAULT_ALLOWED_TOOLS


def test_agent_can_call_current_time(client, conversation):
    # 注册表在测试里是空的（clean_tables 每个用例前会清空 tool_definitions），
    # 工具没注册 = 模型这一轮看不到它 = 调用被拒。先按平台播种的方式注册一次。
    with SessionLocal() as db:
        ensure_current_time_tool(db)
        db.commit()

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": 'CALL:current_time {"tz": "Asia/Shanghai"}'},
    )
    assert response.status_code == 200, response.text

    invocations = client.get("/api/v1/tool-invocations").json()["items"]
    current = next(item for item in invocations if item["tool_name"] == CURRENT_TIME_TOOL)
    assert current["status"] == "succeeded"
    assert current["result"]["weekday_zh"] in {"周一", "周二", "周三", "周四", "周五", "周六", "周日"}
