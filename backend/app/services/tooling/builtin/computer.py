"""``computer.*``：操作本机桌面的内置工具。

这组工具是平台上**执行权限最高**的一档：``computer.click`` / ``computer.type`` /
``computer.key`` 能把输入送到用户的真实桌面上，``computer.screenshot`` 能把桌面
内容读回模型。因此它们的治理姿态与其它内置工具不同：

- **默认不注册**：``settings.computer_enabled`` 为 False 时一个工具都不注册，
  执行期还会再查一次（关掉开关必须**立即**停用，而不是等重启）；
- **键鼠必须有授权**：没有有效授权时，键鼠类操作一律拒绝（403）；
- **截屏与键鼠分开授权**：能看屏幕不等于能敲键盘；
- **不写日志明文**：截图的 base64 只出现在返回值里，不进日志 / 审计。

工具清单（名称固定）：

======================  ====  =========  ==========================================
工具                    审批  只读        作用
======================  ====  =========  ==========================================
computer.list_windows   否    是         列出本机窗口
computer.screenshot     否    是         截屏（整屏或指定窗口）
computer.analyze        否    是         对截图做视觉理解
computer.authorize      否    是         申请授权（作用域 / 窗口 / 时长）
computer.revoke         否    是         撤销授权
computer.click          **是** 否        鼠标点击
computer.type           **是** 否        输入文本
computer.key            **是** 否        按键 / 组合键
======================  ====  =========  ==========================================

审批策略：**键鼠三类恒为 ``requires_approval=True``**，不受
``settings.computer_require_approval`` 影响——那个开关有默认值，关掉它不该
让「往真实桌面敲键盘」变得无需人批。该开关只决定只读工具（``computer.analyze``
这类把屏幕内容送进模型的动作）是否也要人批。

本模块**不 import** ``tooling.core.gateway``：网关要调用工具，工具再回调网关
会形成循环依赖。
"""

from __future__ import annotations

import base64
import logging
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services.computer import AuthorizationError, ComputerError, NotSupportedError
from app.services.computer.authorization import (
    INPUT_SCOPE,
    SCREEN_SCOPE,
    active_grants,
    authorize,
    request_grant,
    revoke_grant,
)
from app.services.computer.capture import capture_screen, capture_window
from app.services.computer.input import click, press_key, type_text
from app.services.computer.vision import analyze_screen
from app.services.computer.windows import foreground_window, list_windows, window_title

logger = logging.getLogger(__name__)

COMPUTER_LIST_WINDOWS_TOOL = "computer.list_windows"
COMPUTER_SCREENSHOT_TOOL = "computer.screenshot"
COMPUTER_ANALYZE_TOOL = "computer.analyze"
COMPUTER_AUTHORIZE_TOOL = "computer.authorize"
COMPUTER_REVOKE_TOOL = "computer.revoke"
COMPUTER_CLICK_TOOL = "computer.click"
COMPUTER_TYPE_TOOL = "computer.type"
COMPUTER_KEY_TOOL = "computer.key"

COMPUTER_TOOL_NAMES: tuple[str, ...] = (
    COMPUTER_LIST_WINDOWS_TOOL,
    COMPUTER_SCREENSHOT_TOOL,
    COMPUTER_ANALYZE_TOOL,
    COMPUTER_AUTHORIZE_TOOL,
    COMPUTER_REVOKE_TOOL,
    COMPUTER_CLICK_TOOL,
    COMPUTER_TYPE_TOOL,
    COMPUTER_KEY_TOOL,
)

#: 会往真实桌面上送输入的工具：恒为 ``requires_approval=True``。
INPUT_TOOL_NAMES: tuple[str, ...] = (
    COMPUTER_CLICK_TOOL,
    COMPUTER_TYPE_TOOL,
    COMPUTER_KEY_TOOL,
)

#: 截屏比列窗口慢（要抓像素、编 PNG），给宽一点的超时。
TOOL_TIMEOUT_SECONDS = 30.0

#: 截图结果里附带的窗口标题条数上限：窗口清单是给模型定位用的上下文，
#: 不是数据库导出，几十条足够。
_MAX_WINDOW_CONTEXT = 50


def _describe(name: str, description: str, schema: dict[str, Any], *, read_only: bool) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "schema": schema,
        "read_only": read_only,
    }


_COMPUTER_TOOLS: tuple[dict[str, Any], ...] = (
    _describe(
        COMPUTER_LIST_WINDOWS_TOOL,
        "列出本机当前打开的顶层窗口（标题、类名、进程号、位置、前台标记）。要操作某个窗口前先用它确认标题。",
        {"type": "object", "properties": {}, "additionalProperties": False},
        read_only=True,
    ),
    _describe(
        COMPUTER_SCREENSHOT_TOOL,
        "截取屏幕（或指定窗口当前显示的内容），返回 PNG。不传 window 参数就是整屏。截图只留在平台侧。",
        {
            "type": "object",
            "properties": {
                "window": {"type": "integer", "description": "要截取的窗口 handle，来自 computer.list_windows"},
                "grant_id": {"type": "string", "description": "已申请的截屏授权 ID"},
            },
            "additionalProperties": False,
        },
        read_only=True,
    ),
    _describe(
        COMPUTER_ANALYZE_TOOL,
        "对屏幕截图做视觉理解：识别屏幕上的文字、可交互控件、表格结构、异常之处与看不清的区域。",
        {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "maxLength": 2000, "description": "想重点看什么（可留空）"},
                "window": {"type": "integer", "description": "要分析的窗口 handle，留空则分析整屏"},
                "grant_id": {"type": "string", "description": "已申请的截屏授权 ID"},
            },
            "additionalProperties": False,
        },
        read_only=True,
    ),
    _describe(
        COMPUTER_AUTHORIZE_TOOL,
        "申请一次电脑操作授权。scope=screen 只授权看屏幕，scope=input 授权键鼠输入；"
        "windows 限定可操作的窗口标题；ttl_seconds 限定有效秒数。",
        {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": [SCREEN_SCOPE, INPUT_SCOPE]},
                "windows": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 200},
                    "description": "允许操作的窗口标题（大小写不敏感的子串匹配）；留空 = 不限窗口",
                },
                "ttl_seconds": {"type": "integer", "minimum": 1, "maximum": 3600},
            },
            "required": ["scope"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    _describe(
        COMPUTER_REVOKE_TOOL,
        "撤销一条电脑操作授权。撤销后该授权立刻失效。",
        {
            "type": "object",
            "properties": {"grant_id": {"type": "string", "maxLength": 64}},
            "required": ["grant_id"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    _describe(
        COMPUTER_CLICK_TOOL,
        "在屏幕上点击鼠标。给出 x / y 就先移动过去再点；都留空表示在当前位置点。",
        {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "double": {"type": "boolean", "default": False},
                "grant_id": {"type": "string", "description": "已申请的键鼠授权 ID"},
            },
            "additionalProperties": False,
        },
        read_only=False,
    ),
    _describe(
        COMPUTER_TYPE_TOOL,
        "在当前焦点位置输入一段文本。支持中文与任意 Unicode。",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string", "maxLength": 4000},
                "grant_id": {"type": "string", "description": "已申请的键鼠授权 ID"},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    _describe(
        COMPUTER_KEY_TOOL,
        "按下并松开一个键或组合键，如 ctrl+s、alt+tab、enter、f5、方向键。",
        {
            "type": "object",
            "properties": {
                "key": {"type": "string", "maxLength": 64, "description": '键名或组合键，如 "ctrl+s"'},
                "grant_id": {"type": "string", "description": "已申请的键鼠授权 ID"},
            },
            "required": ["key"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
)


def _requires_approval(name: str) -> bool:
    """这个工具是否需要人工审批。

    键鼠三类**恒为 True**；只读工具跟随 ``settings.computer_require_approval``
    （把屏幕内容送进模型的动作，运维可以要求逐次人批）。
    """
    if name in INPUT_TOOL_NAMES:
        return True
    return settings.computer_require_approval


def ensure_computer_tools(db: Session) -> list[str]:
    """注册 ``computer.*`` 工具；总开关关闭时**一个都不注册**。

    返回新建的工具名。已注册过的不会重复注册。
    """
    if not settings.computer_enabled:
        return []
    existing = set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(COMPUTER_TOOL_NAMES))))
    created: list[str] = []
    for tool in _COMPUTER_TOOLS:
        if tool["name"] in existing:
            continue
        db.add(
            ToolDefinition(
                name=tool["name"],
                description=tool["description"],
                input_schema=tool["schema"],
                execution_type="builtin",
                enabled=True,
                read_only=tool["read_only"],
                requires_approval=_requires_approval(tool["name"]),
                timeout_seconds=TOOL_TIMEOUT_SECONDS,
            )
        )
        created.append(tool["name"])
    if created:
        db.flush()
        logger.info("已注册电脑操作工具", extra={"fields": {"tools": created}})
    return created


def _disabled() -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        "电脑操作工具未启用（settings.computer_enabled 为 false）",
        status_code=422,
    )


def _string_or_none(value: object) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _resolve_grant(explicit: str | None, scope: str) -> str:
    """确定这次动作用哪条授权。

    顺序：显式给出的 ``grant_id`` → 调用上下文带进来的 ``grant_id`` →
    当前租户里**唯一**一条该作用域的有效授权。三者都没有就拒绝。

    「唯一一条」这个条件是有意的：多条并存时无法判断模型想用哪条，
    与其猜错一条不如让模型明确指出来。
    """
    if explicit:
        return explicit
    candidates = active_grants(scope)
    if len(candidates) == 1:
        return candidates[0].id
    if not candidates:
        raise AppError(
            ErrorCode.POLICY_DENIED,
            f"没有有效的 {scope} 授权，请先用 computer.authorize 申请一条",
            status_code=403,
            details={"reason": "grant_not_found", "scope": scope},
        )
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        f"当前有多条 {scope} 授权，请显式指定 grant_id",
        status_code=422,
        details={"reason": "grant_ambiguous", "scope": scope, "candidates": len(candidates)},
    )


def _foreground_title() -> str:
    """当前前台窗口的标题（授权范围校验用）。取不到就返回空字符串。"""
    try:
        window = foreground_window()
    except ComputerError:
        return ""
    return window["title"] if window else ""


def _window_titles() -> list[str]:
    """当前可见窗口的标题列表（给模型定位用）。"""
    try:
        windows = list_windows(visible_only=True)
    except ComputerError:
        return []
    return [str(window["title"]) for window in windows[:_MAX_WINDOW_CONTEXT]]


def _capture(handle: int | None) -> dict[str, Any]:
    """截屏。``handle`` 为 ``None`` 表示整屏。"""
    if handle is None:
        return dict(
            capture_screen(
                edge_limit=settings.computer_max_screen_edge,
                max_bytes=settings.computer_max_capture_bytes,
            )
        )
    return dict(
        capture_window(
            handle,
            edge_limit=settings.computer_max_screen_edge,
            max_bytes=settings.computer_max_capture_bytes,
        )
    )


def _run_list_windows(arguments: dict[str, Any]) -> dict[str, Any]:
    windows = list_windows(visible_only=True)
    return {
        "windows": [
            {
                "handle": window["handle"],
                "title": window["title"],
                "class_name": window["class_name"],
                "pid": window["pid"],
                "rect": dict(window["rect"]),
                "foreground": window["foreground"],
            }
            for window in windows
        ],
        "count": len(windows),
    }


def _run_screenshot(arguments: dict[str, Any], *, grant_id: str | None) -> dict[str, Any]:
    scope_grant = _resolve_grant(_string_or_none(arguments.get("grant_id")) or grant_id, SCREEN_SCOPE)
    handle = _as_int(arguments.get("window"))
    if handle is None:
        # 整屏截取：校验的是前台窗口（截屏落在哪个窗口上由它决定）。
        authorize(scope_grant, SCREEN_SCOPE, window_title=_foreground_title())
        capture = _capture(None)
        titles = _window_titles()
    else:
        title = window_title(handle)
        authorize(scope_grant, SCREEN_SCOPE, window_title=title)
        capture = _capture(handle)
        titles = [title] if title else []
    png = capture["png"]
    return {
        "image_url": f"data:image/png;base64,{base64.b64encode(png).decode('ascii')}",
        "width": capture["width"],
        "height": capture["height"],
        "scaled": capture["scaled"],
        "windows": titles,
        "grant_id": scope_grant,
    }


async def _run_analyze(arguments: dict[str, Any], *, grant_id: str | None) -> dict[str, Any]:
    scope_grant = _resolve_grant(_string_or_none(arguments.get("grant_id")) or grant_id, SCREEN_SCOPE)
    handle = _as_int(arguments.get("window"))
    if handle is None:
        authorize(scope_grant, SCREEN_SCOPE, window_title=_foreground_title())
    else:
        authorize(scope_grant, SCREEN_SCOPE, window_title=window_title(handle))
    capture = _capture(handle)
    analysis = await analyze_screen(capture["png"], str(arguments.get("prompt") or ""))
    return {
        "analysis": analysis,
        "width": capture["width"],
        "height": capture["height"],
        "scaled": capture["scaled"],
        "grant_id": scope_grant,
    }


def _run_authorize(arguments: dict[str, Any]) -> dict[str, Any]:
    scope = str(arguments.get("scope") or "")
    windows = arguments.get("windows")
    window_list = [str(item) for item in windows] if isinstance(windows, list) else None
    ttl = _as_int(arguments.get("ttl_seconds"))
    grant = request_grant(scope, windows=window_list, ttl_seconds=ttl)
    remaining = max(0, int(grant.expires_at - time.time()))
    return {
        "grant_id": grant.id,
        "scope": grant.scope,
        "windows": list(grant.windows),
        "expires_at": datetime.fromtimestamp(grant.expires_at, UTC).isoformat(),
        "ttl_seconds": remaining,
    }


def _run_revoke(arguments: dict[str, Any]) -> dict[str, Any]:
    grant_id = _string_or_none(arguments.get("grant_id")) or ""
    return {"grant_id": grant_id, "revoked": revoke_grant(grant_id)}


def _run_click(arguments: dict[str, Any], *, grant_id: str | None) -> dict[str, Any]:
    scope_grant = _resolve_grant(_string_or_none(arguments.get("grant_id")) or grant_id, INPUT_SCOPE)
    # 输入落在前台窗口上，所以校验的是前台窗口的标题。
    authorize(scope_grant, INPUT_SCOPE, window_title=_foreground_title())
    x = _as_int(arguments.get("x"))
    y = _as_int(arguments.get("y"))
    button = str(arguments.get("button") or "left")
    double = bool(arguments.get("double") or False)
    click(x, y, button=button, double=double)
    return {"clicked": True, "x": x, "y": y, "button": button, "double": double, "grant_id": scope_grant}


def _run_type(arguments: dict[str, Any], *, grant_id: str | None) -> dict[str, Any]:
    scope_grant = _resolve_grant(_string_or_none(arguments.get("grant_id")) or grant_id, INPUT_SCOPE)
    authorize(scope_grant, INPUT_SCOPE, window_title=_foreground_title())
    text = str(arguments.get("text") or "")
    type_text(text)
    # 只回报字符数：**不回显注入的文本**（可能是密码 / 验证码）。
    return {"typed": True, "characters": len(text), "grant_id": scope_grant}


def _run_key(arguments: dict[str, Any], *, grant_id: str | None) -> dict[str, Any]:
    scope_grant = _resolve_grant(_string_or_none(arguments.get("grant_id")) or grant_id, INPUT_SCOPE)
    authorize(scope_grant, INPUT_SCOPE, window_title=_foreground_title())
    key = str(arguments.get("key") or "")
    press_key(key)
    return {"pressed": True, "key": key, "grant_id": scope_grant}


async def run_computer_tool(
    db: Session,
    arguments: dict[str, Any],
    *,
    name: str,
    run_id: str,
    invocation_id: str,
    grant_id: str | None = None,
) -> dict[str, Any]:
    """执行一个 ``computer.*`` 工具。统一入口，按 ``name`` 分发。

    :param db: 数据库会话（保留给后续的审计 / 产物登记）。
    :param arguments: 模型给的参数。
    :param name: 工具名。
    :param run_id: 运行 ID。
    :param invocation_id: 调用 ID。
    :param grant_id: 运行上下文里带进来的授权 ID（模型没显式指定时用它）。
    """
    del db, run_id, invocation_id
    if not settings.computer_enabled:
        raise _disabled()
    if name not in COMPUTER_TOOL_NAMES:
        raise AppError(ErrorCode.TOOL_NOT_FOUND, f"未知的电脑操作工具：{name}", status_code=404)

    try:
        if name == COMPUTER_LIST_WINDOWS_TOOL:
            return _run_list_windows(arguments)
        if name == COMPUTER_SCREENSHOT_TOOL:
            return _run_screenshot(arguments, grant_id=grant_id)
        if name == COMPUTER_ANALYZE_TOOL:
            return await _run_analyze(arguments, grant_id=grant_id)
        if name == COMPUTER_AUTHORIZE_TOOL:
            return _run_authorize(arguments)
        if name == COMPUTER_REVOKE_TOOL:
            return _run_revoke(arguments)
        if name == COMPUTER_CLICK_TOOL:
            return _run_click(arguments, grant_id=grant_id)
        if name == COMPUTER_TYPE_TOOL:
            return _run_type(arguments, grant_id=grant_id)
        if name == COMPUTER_KEY_TOOL:
            return _run_key(arguments, grant_id=grant_id)
    except NotSupportedError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            exc.message or "not supported on this platform",
            status_code=422,
            details={"reason": exc.reason},
        ) from exc
    except AuthorizationError as exc:
        raise AppError(
            ErrorCode.POLICY_DENIED,
            exc.message or "computer operation is not authorized",
            status_code=403,
            details={"reason": exc.reason},
        ) from exc
    except ComputerError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            exc.message or "computer operation failed",
            status_code=500,
            details={"reason": exc.reason},
        ) from exc
    raise AppError(ErrorCode.TOOL_NOT_FOUND, f"未知的电脑操作工具：{name}", status_code=404)


__all__ = [
    "COMPUTER_ANALYZE_TOOL",
    "COMPUTER_AUTHORIZE_TOOL",
    "COMPUTER_CLICK_TOOL",
    "COMPUTER_KEY_TOOL",
    "COMPUTER_LIST_WINDOWS_TOOL",
    "COMPUTER_REVOKE_TOOL",
    "COMPUTER_SCREENSHOT_TOOL",
    "COMPUTER_TOOL_NAMES",
    "COMPUTER_TYPE_TOOL",
    "ensure_computer_tools",
    "run_computer_tool",
]
