"""`computer.*`：授权模型、PNG 编码与工具编排。

**这里不碰真实桌面。** CI 是 Ubuntu 裸 runner，没有窗口、没有 GDI、也没有
可点的鼠标。所以：

- 纯函数（授权状态机、PNG 编码、组合键解析、结果归一化）直接测；
- Win32 专有路径用 ``monkeypatch`` 换成假实现，验证**编排**（谁被调用、
  返回结构长什么样），而不是验证 GDI 本身；
- 非 Windows 上「不支持」的分支照样要测到（这是优雅降级的核心承诺）。

真机行为（GDI 抓屏、``SendInput``）需要真实的 Windows 桌面，属于手工验收，
不进 CI。
"""

from __future__ import annotations

import asyncio
import os
import struct
import time
import zlib
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.computer import AuthorizationError, ComputerError, NotSupportedError
from app.services.computer import authorization as authorization_module
from app.services.computer import capture as capture_module
from app.services.computer import input as input_module
from app.services.computer import windows as windows_module
from app.services.computer.authorization import (
    INPUT_SCOPE,
    MAX_TTL_SECONDS,
    SCREEN_SCOPE,
    active_grants,
    authorize,
    get_grant,
    request_grant,
    revoke_grant,
)
from app.services.computer.capture import _bgra_to_rgb, encode_png
from app.services.computer.input import parse_key_combo
from app.services.computer.vision import (
    analyze_screen,
    has_analyzer,
    normalize_analysis,
    register_analyzer,
)
from app.services.computer.windows import foreground_window, list_windows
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
    run_computer_tool,
)

IS_WINDOWS = os.name == "nt"


@pytest.fixture(autouse=True)
def _clean_grants():
    """每个用例前后清空进程内的授权表，避免用例之间互相影响。"""
    authorization_module._GRANTS.clear()
    yield
    authorization_module._GRANTS.clear()


@pytest.fixture
def enabled(monkeypatch):
    """打开 ``computer_enabled`` 总开关。"""
    monkeypatch.setattr(settings, "computer_enabled", True)
    return True


# ---------------------------------------------------------------------------
# 授权模型
# ---------------------------------------------------------------------------


def test_grant_is_issued_with_scope_and_expiry():
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    assert grant.scope == INPUT_SCOPE
    assert grant.revoked is False
    assert grant.expires_at > 0
    assert get_grant(grant.id) == grant


def test_grant_scope_must_be_known():
    with pytest.raises(AuthorizationError):
        request_grant("keyboard")


def test_ttl_is_capped():
    """TTL 封顶：不能让一次授权比一个工作日还长。"""
    grant = request_grant(SCREEN_SCOPE, ttl_seconds=99999)

    assert grant.expires_at - _now() <= MAX_TTL_SECONDS + 1


def test_ttl_must_be_positive():
    with pytest.raises(AuthorizationError):
        request_grant(SCREEN_SCOPE, ttl_seconds=0)


def test_expired_grant_is_not_active():
    grant = request_grant(SCREEN_SCOPE, ttl_seconds=1)
    _expire(grant.id)

    assert grant.id not in [item.id for item in active_grants()]
    assert get_grant(grant.id) is not None  # 记录还在，只是失效了


def test_revoked_grant_is_not_active():
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    assert revoke_grant(grant.id) is True
    assert grant.id not in [item.id for item in active_grants()]
    # 撤销是幂等的：再撤一次不会报错，也不会改变结果。
    assert revoke_grant(grant.id) is False


def test_revoke_unknown_grant_returns_false():
    assert revoke_grant("does-not-exist") is False


def test_active_grants_can_filter_by_scope():
    screen = request_grant(SCREEN_SCOPE, ttl_seconds=60)
    input_grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    ids = [item.id for item in active_grants(INPUT_SCOPE)]

    assert input_grant.id in ids
    assert screen.id not in ids


def test_authorize_accepts_a_live_grant():
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    authorize(grant.id, INPUT_SCOPE)


def test_authorize_rejects_unknown_grant():
    with pytest.raises(AuthorizationError):
        authorize("nope", INPUT_SCOPE)


def test_authorize_rejects_revoked_grant():
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)
    revoke_grant(grant.id)

    with pytest.raises(AuthorizationError):
        authorize(grant.id, INPUT_SCOPE)


def test_authorize_rejects_expired_grant():
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)
    _expire(grant.id)

    with pytest.raises(AuthorizationError):
        authorize(grant.id, INPUT_SCOPE)


def test_authorize_rejects_scope_mismatch():
    """截屏授权不能用来敲键盘——两个作用域是分开的。"""
    grant = request_grant(SCREEN_SCOPE, ttl_seconds=60)

    with pytest.raises(AuthorizationError) as exc:
        authorize(grant.id, INPUT_SCOPE)
    assert exc.value.reason == "scope_mismatch"


def test_authorize_rejects_window_outside_scope():
    grant = request_grant(INPUT_SCOPE, windows=["记事本"], ttl_seconds=60)

    authorize(grant.id, INPUT_SCOPE, window_title="记事本 - 未命名")
    with pytest.raises(AuthorizationError) as exc:
        authorize(grant.id, INPUT_SCOPE, window_title="Chrome")
    assert exc.value.reason == "window_not_allowed"


def test_authorize_allows_any_window_when_scope_is_unbounded():
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    authorize(grant.id, INPUT_SCOPE, window_title="任意窗口")


def test_platform_allowlist_blocks_grant_for_other_windows(monkeypatch):
    """平台白名单是硬边界：不允许签发一个覆盖了平台禁用窗口的授权。"""
    monkeypatch.setattr(settings, "computer_allowed_windows", "chrome,code")

    with pytest.raises(AuthorizationError) as exc:
        request_grant(INPUT_SCOPE, windows=["notepad"], ttl_seconds=60)
    assert exc.value.reason == "window_not_allowed"


def test_platform_allowlist_accepts_overlapping_window(monkeypatch):
    monkeypatch.setattr(settings, "computer_allowed_windows", "chrome")

    grant = request_grant(INPUT_SCOPE, windows=["Google Chrome"], ttl_seconds=60)

    assert grant.windows == ("Google Chrome",)


def test_platform_allowlist_is_checked_at_authorize_time(monkeypatch):
    """白名单可能在授权签发之后才被收紧，执行期要再查一次。"""
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)
    monkeypatch.setattr(settings, "computer_allowed_windows", "chrome")

    with pytest.raises(AuthorizationError) as exc:
        authorize(grant.id, INPUT_SCOPE, window_title="记事本")
    assert exc.value.reason == "window_not_allowed"


# ---------------------------------------------------------------------------
# PNG 编码
# ---------------------------------------------------------------------------


def test_png_has_the_expected_signature():
    png = encode_png(2, 2, b"\x00" * (2 * 2 * 3))

    assert png.startswith(b"\x89PNG\r\n\x1a\n")


def test_png_chunk_layout_is_valid():
    """PNG 结构：签名 + IHDR + IDAT + IEND，每个块带 CRC32。"""
    png = encode_png(3, 2, b"\x11" * (3 * 2 * 3))

    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    offset = 8
    tags = []
    while offset < len(png):
        (length,) = struct.unpack(">I", png[offset : offset + 4])
        tag = png[offset + 4 : offset + 8]
        payload = png[offset + 8 : offset + 8 + length]
        (crc,) = struct.unpack(">I", png[offset + 8 + length : offset + 12 + length])
        assert crc == zlib.crc32(tag + payload)
        tags.append(tag)
        offset += 12 + length
    assert tags == [b"IHDR", b"IDAT", b"IEND"]


def test_png_header_declares_rgb_without_alpha():
    png = encode_png(4, 3, b"\x00" * (4 * 3 * 3))
    header = png[16 : 16 + 13]

    width, height, depth, color_type = struct.unpack(">IIBB", header[:10])
    assert (width, height) == (4, 3)
    assert depth == 8
    # color type 2 = truecolor RGB（没有 alpha 通道）
    assert color_type == 2


def test_png_scanlines_can_be_decompressed_back():
    """编码出来的扫描线必须能被 zlib 解回原始像素。

    PNG 的滤波器是可逆的：``Up`` 滤波器存的是「本行 - 上一行」，解码时逐行
    累加即可还原。
    """
    width, height = 5, 4
    pixels = bytes((index * 7 + 3) % 256 for index in range(width * height * 3))

    png = encode_png(width, height, pixels)
    idat = _idat_payload(png)
    raw = zlib.decompress(idat)

    stride = width * 3
    assert len(raw) == height * (stride + 1)
    previous = bytearray(stride)
    for row_index in range(height):
        start = row_index * (stride + 1)
        filter_type = raw[start]
        assert filter_type == 2  # Up
        line = raw[start + 1 : start + 1 + stride]
        restored = bytearray(stride)
        for index in range(stride):
            restored[index] = (line[index] + previous[index]) % 256
        assert bytes(restored) == pixels[row_index * stride : (row_index + 1) * stride]
        previous = restored


def test_encode_png_rejects_mismatched_buffer():
    with pytest.raises(ValueError):
        encode_png(4, 4, b"\x00" * 10)


def test_encode_png_rejects_zero_dimension():
    with pytest.raises(ValueError):
        encode_png(0, 4, b"")


def test_bgra_is_rearranged_into_rgb():
    """GDI 给的是 BGRA，PNG 要的是 RGB——顺序反了就会红蓝互换。"""
    # 一个纯红像素：GDI 内存里是 B=0, G=0, R=255, A=0。
    bgra = bytes([0, 0, 255, 0])

    assert _bgra_to_rgb(bgra, 1, 1) == bytes([255, 0, 0])


def test_bgra_rearrangement_keeps_pixel_order():
    bgra = bytes(
        [
            0,
            0,
            255,
            0,  # 红
            0,
            255,
            0,
            0,  # 绿
            255,
            0,
            0,
            0,  # 蓝
        ]
    )

    assert _bgra_to_rgb(bgra, 3, 1) == bytes([255, 0, 0, 0, 255, 0, 0, 0, 255])


# ---------------------------------------------------------------------------
# 组合键解析
# ---------------------------------------------------------------------------


def test_parse_key_combo_splits_modifiers():
    assert parse_key_combo("ctrl+s") == ["ctrl", "s"]
    assert parse_key_combo("alt+tab") == ["alt", "tab"]
    assert parse_key_combo("Ctrl+Shift+S") == ["ctrl", "shift", "s"]


def test_parse_key_combo_accepts_single_keys():
    assert parse_key_combo("enter") == ["enter"]
    assert parse_key_combo("F5") == ["f5"]
    assert parse_key_combo("esc") == ["esc"]


def test_parse_key_combo_accepts_arrow_keys():
    """方向键：英文名与中文单字都认。"""
    assert parse_key_combo("up") == ["up"]
    assert parse_key_combo("down") == ["down"]
    assert parse_key_combo("左") == ["左"]
    assert parse_key_combo("ctrl+up") == ["ctrl", "up"]


def test_parse_key_combo_rejects_too_many_modifiers():
    with pytest.raises(ComputerError):
        parse_key_combo("ctrl+alt+shift+win+s")


def test_parse_key_combo_rejects_empty():
    with pytest.raises(ComputerError):
        parse_key_combo("  ")


def test_parse_key_combo_rejects_unknown_key():
    with pytest.raises(ComputerError):
        parse_key_combo("ctrl+nosuchkey")


# ---------------------------------------------------------------------------
# 视觉结果归一化
# ---------------------------------------------------------------------------


def test_normalize_fills_missing_fields():
    result = normalize_analysis({"text": ["hello"]})

    assert result["text"] == ["hello"]
    assert result["controls"] == []
    assert result["tables"] == []
    assert result["anomalies"] == []
    assert result["uncertain"] == []
    assert result["raw"] == ""


def test_normalize_keeps_all_fields():
    result = normalize_analysis(
        {
            "text": ["a"],
            "controls": ["按钮"],
            "tables": ["t"],
            "anomalies": ["x"],
            "uncertain": ["u"],
            "raw": "raw text",
        }
    )

    assert result["controls"] == ["按钮"]
    assert result["raw"] == "raw text"


def test_normalize_rejects_non_dict_payload():
    result = normalize_analysis("not a dict")

    assert result["error"] == "invalid_analysis"
    assert result["raw"] == "not a dict"
    assert result["text"] == []


def test_normalize_coerces_scalar_fields():
    result = normalize_analysis({"text": "single"})

    assert result["text"] == ["single"]


def test_analyze_screen_without_analyzer_reports_error():
    register_analyzer(None)

    assert has_analyzer() is False
    result = asyncio.run(analyze_screen(b"\x89PNG", "看看这是什么"))

    assert result["error"] == "no_analyzer"


def test_analyze_screen_uses_the_registered_analyzer():
    seen: dict[str, Any] = {}

    async def fake_analyzer(png: bytes, prompt: str) -> dict[str, Any]:
        seen["png"] = png
        seen["prompt"] = prompt
        return {"text": ["按钮"]}

    register_analyzer(fake_analyzer)
    try:
        assert has_analyzer() is True
        result = asyncio.run(analyze_screen(b"\x89PNG", "找按钮"))
    finally:
        register_analyzer(None)

    assert seen["png"] == b"\x89PNG"
    assert seen["prompt"] == "找按钮"
    assert result["text"] == ["按钮"]
    assert result["controls"] == []


# ---------------------------------------------------------------------------
# 非 Windows 的降级
# ---------------------------------------------------------------------------


@pytest.mark.skipif(IS_WINDOWS, reason="只在非 Windows 上验证降级路径")
def test_windows_apis_degrade_gracefully():
    """非 Windows 上要抛「不支持」，而不是让 ctypes 崩在 import 阶段。"""
    with pytest.raises(NotSupportedError):
        list_windows()
    with pytest.raises(NotSupportedError):
        foreground_window()


@pytest.mark.skipif(IS_WINDOWS, reason="只在非 Windows 上验证降级路径")
def test_capture_degrades_gracefully():
    with pytest.raises(NotSupportedError):
        capture_module.capture_screen()


@pytest.mark.skipif(IS_WINDOWS, reason="只在非 Windows 上验证降级路径")
def test_input_degrades_gracefully():
    with pytest.raises(NotSupportedError):
        input_module.move_cursor(1, 1)
    with pytest.raises(NotSupportedError):
        input_module.click()
    with pytest.raises(NotSupportedError):
        input_module.type_text("x")
    with pytest.raises(NotSupportedError):
        input_module.press_key("enter")


def test_non_windows_paths_raise_not_supported(monkeypatch):
    """降级分支在**任何**平台上都要被测到。

    CI 是 Ubuntu，开发机是 Windows：只靠 ``skipif`` 的话，降级分支在 Windows
    上永远跑不到。这里把模块里的 ``os`` 换成一个 ``name != "nt"`` 的替身，
    强制走「不支持」那条路。
    """

    class _NotWindows:
        name = "posix"

    for module in (capture_module, input_module, windows_module):
        monkeypatch.setattr(module, "os", _NotWindows)

    with pytest.raises(NotSupportedError):
        windows_module.list_windows()
    with pytest.raises(NotSupportedError):
        windows_module.foreground_window()
    with pytest.raises(NotSupportedError):
        windows_module.window_title(1)
    with pytest.raises(NotSupportedError):
        capture_module.capture_screen()
    with pytest.raises(NotSupportedError):
        capture_module.capture_window(1)
    with pytest.raises(NotSupportedError):
        input_module.move_cursor(1, 1)
    with pytest.raises(NotSupportedError):
        input_module.click()
    with pytest.raises(NotSupportedError):
        input_module.type_text("x")
    with pytest.raises(NotSupportedError):
        input_module.press_key("enter")


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------


def test_registration_is_off_by_default(client):
    with SessionLocal() as db:
        assert ensure_computer_tools(db) == []
        assert db.scalar(select(ToolDefinition).where(ToolDefinition.name == COMPUTER_CLICK_TOOL)) is None


def test_registration_creates_every_tool(client, enabled):
    with SessionLocal() as db:
        created = ensure_computer_tools(db)
        db.commit()

        assert set(created) == set(COMPUTER_TOOL_NAMES)
        assert len(COMPUTER_TOOL_NAMES) == 8

        rows = {
            row.name: row
            for row in db.scalars(select(ToolDefinition).where(ToolDefinition.name.in_(COMPUTER_TOOL_NAMES)))
        }
        assert set(rows) == set(COMPUTER_TOOL_NAMES)
        assert all(row.execution_type == "builtin" for row in rows.values())
        assert all(row.enabled for row in rows.values())

        # 键鼠三类恒为 True：它们会把输入送到真实桌面上。
        for name in (COMPUTER_CLICK_TOOL, COMPUTER_TYPE_TOOL, COMPUTER_KEY_TOOL):
            assert rows[name].requires_approval is True
            assert rows[name].read_only is False

        # 只读工具不应被当成写操作。
        for name in (
            COMPUTER_LIST_WINDOWS_TOOL,
            COMPUTER_SCREENSHOT_TOOL,
            COMPUTER_ANALYZE_TOOL,
            COMPUTER_AUTHORIZE_TOOL,
            COMPUTER_REVOKE_TOOL,
        ):
            assert rows[name].read_only is True

        # 第二次播种不该重复插入
        assert ensure_computer_tools(db) == []


def test_registration_read_only_tools_follow_the_approval_switch(client, enabled, monkeypatch):
    monkeypatch.setattr(settings, "computer_require_approval", False)

    with SessionLocal() as db:
        ensure_computer_tools(db)
        db.commit()
        row = db.scalar(select(ToolDefinition).where(ToolDefinition.name == COMPUTER_ANALYZE_TOOL))

    assert row is not None
    assert row.requires_approval is False


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def test_run_is_refused_when_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "computer_enabled", False)

    with pytest.raises(AppError) as exc:
        asyncio.run(
            run_computer_tool(
                SessionLocal(),
                {},
                name=COMPUTER_LIST_WINDOWS_TOOL,
                run_id="run-1",
                invocation_id="inv-1",
            )
        )
    assert exc.value.status_code == 422


def test_unknown_tool_is_rejected(client, enabled):
    with pytest.raises(AppError) as exc:
        asyncio.run(
            run_computer_tool(
                SessionLocal(),
                {},
                name="computer.nope",
                run_id="run-1",
                invocation_id="inv-1",
            )
        )
    assert exc.value.status_code == 404


def test_list_windows_returns_the_window_list(client, enabled, monkeypatch):
    monkeypatch.setattr(
        computer_tools,
        "list_windows",
        lambda visible_only=True: [
            {
                "handle": 11,
                "title": "记事本",
                "class_name": "Notepad",
                "pid": 4242,
                "rect": {"x": 0, "y": 0, "width": 100, "height": 200},
                "foreground": True,
            }
        ],
    )

    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {},
            name=COMPUTER_LIST_WINDOWS_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert result["count"] == 1
    assert result["windows"][0]["title"] == "记事本"
    assert result["windows"][0]["foreground"] is True


def test_input_tools_require_a_grant(client, enabled):
    """没有有效授权时，键鼠输入一律拒绝。"""
    with pytest.raises(AppError) as exc:
        asyncio.run(
            run_computer_tool(
                SessionLocal(),
                {"text": "hello"},
                name=COMPUTER_TYPE_TOOL,
                run_id="run-1",
                invocation_id="inv-1",
            )
        )
    assert exc.value.status_code == 403


def test_input_tools_reject_an_expired_grant(client, enabled):
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)
    _expire(grant.id)

    with pytest.raises(AppError) as exc:
        asyncio.run(
            run_computer_tool(
                SessionLocal(),
                {"text": "hello", "grant_id": grant.id},
                name=COMPUTER_TYPE_TOOL,
                run_id="run-1",
                invocation_id="inv-1",
            )
        )
    assert exc.value.status_code == 403


def test_input_tools_reject_a_screen_grant(client, enabled):
    """截屏授权不能拿来敲键盘。"""
    grant = request_grant(SCREEN_SCOPE, ttl_seconds=60)

    with pytest.raises(AppError) as exc:
        asyncio.run(
            run_computer_tool(
                SessionLocal(),
                {"text": "hello", "grant_id": grant.id},
                name=COMPUTER_TYPE_TOOL,
                run_id="run-1",
                invocation_id="inv-1",
            )
        )
    assert exc.value.status_code == 403
    assert exc.value.details == {"reason": "scope_mismatch"}


def test_type_tool_never_echoes_the_typed_text(client, enabled, monkeypatch):
    """注入的文本可能含密码，不能出现在返回值里。"""
    monkeypatch.setattr(computer_tools, "foreground_window", lambda: None)
    typed: list[str] = []
    monkeypatch.setattr(computer_tools, "type_text", typed.append)
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {"text": "hunter2", "grant_id": grant.id},
            name=COMPUTER_TYPE_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert typed == ["hunter2"]
    assert result["characters"] == 7
    assert "hunter2" not in str(result)


def test_click_tool_passes_the_coordinates(client, enabled, monkeypatch):
    monkeypatch.setattr(computer_tools, "foreground_window", lambda: None)
    calls: list[dict[str, Any]] = []

    def fake_click(*args: Any, **kwargs: Any) -> None:
        calls.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(computer_tools, "click", fake_click)
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {"x": 10, "y": 20, "button": "right", "double": True, "grant_id": grant.id},
            name=COMPUTER_CLICK_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert calls[0]["args"] == (10, 20)
    assert calls[0]["kwargs"] == {"button": "right", "double": True}
    assert result["clicked"] is True
    assert result["x"] == 10


def test_key_tool_passes_the_key(client, enabled, monkeypatch):
    monkeypatch.setattr(computer_tools, "foreground_window", lambda: None)
    pressed: list[str] = []
    monkeypatch.setattr(computer_tools, "press_key", pressed.append)
    grant = request_grant(INPUT_SCOPE, ttl_seconds=60)

    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {"key": "ctrl+s", "grant_id": grant.id},
            name=COMPUTER_KEY_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert pressed == ["ctrl+s"]
    assert result["pressed"] is True


def test_screenshot_returns_a_png_data_uri(client, enabled, monkeypatch):
    monkeypatch.setattr(computer_tools, "foreground_window", lambda: None)
    monkeypatch.setattr(computer_tools, "_window_titles", lambda: ["记事本"])
    monkeypatch.setattr(
        computer_tools,
        "capture_screen",
        lambda **kwargs: {"png": b"\x89PNG\r\n\x1a\n", "width": 640, "height": 480, "scaled": False},
    )
    grant = request_grant(SCREEN_SCOPE, ttl_seconds=60)

    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {"grant_id": grant.id},
            name=COMPUTER_SCREENSHOT_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert result["image_url"].startswith("data:image/png;base64,")
    assert result["width"] == 640
    assert result["height"] == 480
    assert result["scaled"] is False
    assert result["windows"] == ["记事本"]
    assert result["grant_id"] == grant.id


def test_screenshot_of_a_window_uses_that_window_title(client, enabled, monkeypatch):
    monkeypatch.setattr(computer_tools, "window_title", lambda handle: "记事本 - 未命名")
    monkeypatch.setattr(
        computer_tools,
        "capture_window",
        lambda handle, **kwargs: {"png": b"\x89PNG", "width": 100, "height": 50, "scaled": True},
    )
    grant = request_grant(SCREEN_SCOPE, windows=["记事本"], ttl_seconds=60)

    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {"window": 7, "grant_id": grant.id},
            name=COMPUTER_SCREENSHOT_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert result["width"] == 100
    assert result["scaled"] is True
    assert result["windows"] == ["记事本 - 未命名"]


def test_screenshot_rejects_a_window_outside_the_grant(client, enabled, monkeypatch):
    monkeypatch.setattr(computer_tools, "window_title", lambda handle: "Chrome")
    grant = request_grant(SCREEN_SCOPE, windows=["记事本"], ttl_seconds=60)

    with pytest.raises(AppError) as exc:
        asyncio.run(
            run_computer_tool(
                SessionLocal(),
                {"window": 7, "grant_id": grant.id},
                name=COMPUTER_SCREENSHOT_TOOL,
                run_id="run-1",
                invocation_id="inv-1",
            )
        )
    assert exc.value.status_code == 403


def test_analyze_returns_the_structured_analysis(client, enabled, monkeypatch):
    monkeypatch.setattr(computer_tools, "foreground_window", lambda: None)
    monkeypatch.setattr(
        computer_tools,
        "capture_screen",
        lambda **kwargs: {"png": b"\x89PNG", "width": 800, "height": 600, "scaled": False},
    )

    async def fake_analyzer(png: bytes, prompt: str) -> dict[str, Any]:
        return {"text": ["标题"], "controls": ["确定"]}

    register_analyzer(fake_analyzer)
    try:
        grant = request_grant(SCREEN_SCOPE, ttl_seconds=60)
        result = asyncio.run(
            run_computer_tool(
                SessionLocal(),
                {"grant_id": grant.id, "prompt": "找按钮"},
                name=COMPUTER_ANALYZE_TOOL,
                run_id="run-1",
                invocation_id="inv-1",
            )
        )
    finally:
        register_analyzer(None)

    assert result["analysis"]["text"] == ["标题"]
    assert result["analysis"]["controls"] == ["确定"]
    assert result["analysis"]["tables"] == []
    assert result["width"] == 800


def test_authorize_tool_issues_a_grant(client, enabled):
    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {"scope": INPUT_SCOPE, "windows": ["记事本"], "ttl_seconds": 120},
            name=COMPUTER_AUTHORIZE_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert result["scope"] == INPUT_SCOPE
    assert result["windows"] == ["记事本"]
    assert result["ttl_seconds"] <= 120
    assert result["grant_id"]
    assert result["expires_at"]


def test_revoke_tool_revokes_the_grant(client, enabled):
    grant = request_grant(SCREEN_SCOPE, ttl_seconds=60)

    result = asyncio.run(
        run_computer_tool(
            SessionLocal(),
            {"grant_id": grant.id},
            name=COMPUTER_REVOKE_TOOL,
            run_id="run-1",
            invocation_id="inv-1",
        )
    )

    assert result["revoked"] is True
    assert get_grant(grant.id) is not None
    assert get_grant(grant.id).revoked is True


def test_ambiguous_grants_require_an_explicit_id(client, enabled):
    """多条授权并存时不能猜——要模型明确指出来。"""
    request_grant(INPUT_SCOPE, ttl_seconds=60)
    request_grant(INPUT_SCOPE, ttl_seconds=60)
    monkey = computer_tools.foreground_window
    computer_tools.foreground_window = lambda: None  # type: ignore[assignment]
    try:
        with pytest.raises(AppError) as exc:
            asyncio.run(
                run_computer_tool(
                    SessionLocal(),
                    {"text": "hi"},
                    name=COMPUTER_TYPE_TOOL,
                    run_id="run-1",
                    invocation_id="inv-1",
                )
            )
        assert exc.value.status_code == 422
    finally:
        computer_tools.foreground_window = monkey  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _now() -> float:
    return time.time()


def _expire(grant_id: str) -> None:
    """把一条授权推到过期（改存储里的 expires_at）。"""
    with authorization_module._LOCK:
        table = authorization_module._tenant_grants()
        grant = table[grant_id]
        table[grant_id] = replace(grant, expires_at=0.0)


def _idat_payload(png: bytes) -> bytes:
    """从 PNG 里取出 IDAT 块的内容。"""
    offset = 8
    while offset < len(png):
        (length,) = struct.unpack(">I", png[offset : offset + 4])
        tag = png[offset + 4 : offset + 8]
        payload = png[offset + 8 : offset + 8 + length]
        if tag == b"IDAT":
            return payload
        offset += 12 + length
    raise AssertionError("no IDAT chunk")
