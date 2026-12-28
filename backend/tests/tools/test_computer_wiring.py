"""电脑操作工具的**接线层**用例（backlog 233 / 234）。

工具层的行为（授权状态机、PNG 编码、按键解析）在
`tests/tools/test_computer.py` 里；这里只管「接得上吗」：

- 总开关关着时一个工具都不注册；
- 打开时八个工具都注册，且键鼠三类恒需人工审批；
- 网关引用的确实是工具层那三个入口（签名漂移会被这里抓住）；
- 视觉分析器只在能力打开时才注册。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.agents.runtime import agent_harness
from app.services.computer import vision
from app.services.tooling.builtin import computer as computer_tools
from app.services.tooling.builtin.computer import (
    COMPUTER_ANALYZE_TOOL,
    COMPUTER_AUTHORIZE_TOOL,
    COMPUTER_CLICK_TOOL,
    COMPUTER_KEY_TOOL,
    COMPUTER_LIST_WINDOWS_TOOL,
    COMPUTER_REVOKE_TOOL,
    COMPUTER_SCREENSHOT_TOOL,
    COMPUTER_TOOL_NAMES,
    COMPUTER_TYPE_TOOL,
    ensure_computer_tools,
)
from app.services.tooling.core import gateway as gateway_module


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "computer_enabled", True)
    monkeypatch.setattr(settings, "computer_require_approval", True)


def _registered(db) -> dict[str, ToolDefinition]:
    rows = db.scalars(select(ToolDefinition).where(ToolDefinition.name.in_(COMPUTER_TOOL_NAMES))).all()
    return {row.name: row for row in rows}


def test_the_master_switch_registers_nothing(monkeypatch):
    """默认关闭：一个工具都不注册——这条是这组能力的底线。"""
    monkeypatch.setattr(settings, "computer_enabled", False)
    with SessionLocal() as db:
        assert ensure_computer_tools(db) == []


def test_all_eight_tools_are_registered_when_enabled(enabled):
    with SessionLocal() as db:
        created = ensure_computer_tools(db)
        db.commit()
        rows = _registered(db)
    assert len(created) == 8
    assert set(rows) == {
        COMPUTER_LIST_WINDOWS_TOOL,
        COMPUTER_SCREENSHOT_TOOL,
        COMPUTER_ANALYZE_TOOL,
        COMPUTER_AUTHORIZE_TOOL,
        COMPUTER_REVOKE_TOOL,
        COMPUTER_CLICK_TOOL,
        COMPUTER_TYPE_TOOL,
        COMPUTER_KEY_TOOL,
    }
    assert set(COMPUTER_TOOL_NAMES) == set(rows)


def test_the_keyboard_and_mouse_tools_always_require_approval(enabled):
    """键鼠三类恒需人批——不管 `computer_require_approval` 怎么配。"""
    with SessionLocal() as db:
        ensure_computer_tools(db)
        db.commit()
        rows = _registered(db)
    for name in (COMPUTER_CLICK_TOOL, COMPUTER_TYPE_TOOL, COMPUTER_KEY_TOOL):
        assert rows[name].requires_approval is True
    # 只读工具跟随 `computer_require_approval`。
    assert rows[COMPUTER_SCREENSHOT_TOOL].requires_approval is True
    assert rows[COMPUTER_ANALYZE_TOOL].requires_approval is True


def test_read_only_tools_follow_the_approval_switch(monkeypatch):
    monkeypatch.setattr(settings, "computer_enabled", True)
    monkeypatch.setattr(settings, "computer_require_approval", False)
    with SessionLocal() as db:
        ensure_computer_tools(db)
        db.commit()
        rows = _registered(db)
    assert rows[COMPUTER_SCREENSHOT_TOOL].requires_approval is False
    # 键鼠三类不受影响。
    assert rows[COMPUTER_CLICK_TOOL].requires_approval is True


def test_the_gateway_wires_the_computer_tools():
    """网关引用的必须就是工具层那三个入口。

    工具注册了但网关引的是另一个函数，模型调用时会得到
    「没有可用的内置实现」——这类漂移在这里挡住。
    """
    assert gateway_module.COMPUTER_TOOL_NAMES == computer_tools.COMPUTER_TOOL_NAMES
    assert gateway_module.run_computer_tool is computer_tools.run_computer_tool
    assert gateway_module.ensure_computer_tools is computer_tools.ensure_computer_tools


def test_the_vision_analyzer_is_registered_only_when_enabled(monkeypatch):
    """能力关着时不注册分析器：没有 `computer.analyze`，注册纯属浪费。"""
    run = object.__new__(agent_harness.HarnessRun)
    fake_gateway: Any = object()
    vision.register_analyzer(None)
    try:
        monkeypatch.setattr(settings, "computer_enabled", False)
        run._register_screen_analyzer(fake_gateway)
        assert vision.has_analyzer() is False

        monkeypatch.setattr(settings, "computer_enabled", True)
        run._register_screen_analyzer(fake_gateway)
        assert vision.has_analyzer() is True
    finally:
        vision.register_analyzer(None)
