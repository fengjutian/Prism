"""键盘与鼠标注入：Win32 ``SendInput``。

**这是整个平台执行权限最高的一档能力**：调用它等于把用户的真实桌面当成
Agent 的手。所以本模块只做「怎么把一个动作送进去」，**不做「该不该送」**——
授权判断在上层（:mod:`app.services.computer.authorization`），本模块只保证
动作本身是精确的。

## 为什么用 ``SendInput`` 而不是 ``keybd_event``

``keybd_event`` 已被微软标注为过时；``SendInput`` 能一次性提交一批输入，
还能区分「按下了哪个键」和「这次输入的是哪个 Unicode 字符」。

## 中文输入靠 ``KEYEVENTF_UNICODE``

``SendInput`` 的 ``KEYBDINPUT`` 里可以填 ``wScan`` + ``KEYEVENTF_UNICODE``，
直接送 Unicode 码位。用 scan code 的老办法打不出中文（要切输入法、
还要处理 IME 组合），而码位是可以逐字符送出的，任何 Unicode 都能打。

## 鼠标用绝对坐标

``MOUSEEVENTF_ABSOLUTE`` 把坐标解释成 0..65535 的虚拟屏幕比例，因此要按
屏幕分辨率归一化。带上 ``MOUSEEVENTF_VIRTUALDESK`` 时坐标原点在**虚拟桌面**
（多显示器）的左上角，而不是主屏。

## 不回显输入内容

注入的文本是用户的输入（可能含密码、验证码）。本模块的任何返回值与异常
都**不包含**它——只回报「打了多少字符」这类计数。
"""

from __future__ import annotations

import ctypes
import os
import time
from collections.abc import Callable

from app.services.computer import ComputerError, NotSupportedError

_LIBRARY_LOADER: Callable[..., ctypes.CDLL] = getattr(ctypes, "WinDLL", ctypes.CDLL)

#: ``INPUT_MOUSE`` / ``INPUT_KEYBOARD``。
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1

#: 鼠标事件标志。
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000

#: 键盘事件标志。
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

#: 绝对坐标的归一化上限。
_ABSOLUTE_MAX = 65535

#: 修饰键的虚拟键码。
_VK_CONTROL = 0x11
_VK_SHIFT = 0x10
_VK_MENU = 0x12
_VK_LWIN = 0x5B
_VK_RWIN = 0x5C

#: 单键的虚拟键码。只覆盖常用键；组合键里的字母 / 数字走 Unicode 通道。
_VIRTUAL_KEYS: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": _VK_SHIFT,
    "ctrl": _VK_CONTROL,
    "control": _VK_CONTROL,
    "alt": _VK_MENU,
    "menu": _VK_MENU,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    # 方向键也认中文单字：模型用中文描述「往上按」比英文更自然。
    "左": 0x25,
    "上": 0x26,
    "右": 0x27,
    "下": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": _VK_LWIN,
    "lwin": _VK_LWIN,
    "rwin": _VK_RWIN,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}

#: 组合键里最多允许几个修饰键。超过就拒绝——组合键越复杂越容易误触。
MAX_MODIFIERS = 3


def _require_windows() -> None:
    if os.name != "nt":
        raise NotSupportedError("键盘与鼠标注入只在 Windows 上可用")


def _library(name: str) -> ctypes.CDLL:
    return _LIBRARY_LOADER(name, use_last_error=True)


class _MouseInput(ctypes.Structure):
    """``MOUSEINPUT``。"""

    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KeyboardInput(ctypes.Structure):
    """``KEYBDINPUT``。"""

    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HardwareInput(ctypes.Structure):
    """``HARDWAREINPUT``。本模块不用它，但 ``INPUT`` 的联合体需要它占位。"""

    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _InputUnion(ctypes.Union):
    """``INPUT`` 的联合体。"""

    _fields_ = [
        ("mi", _MouseInput),
        ("ki", _KeyboardInput),
        ("hi", _HardwareInput),
    ]


class _Input(ctypes.Structure):
    """``INPUT``。"""

    _anonymous_ = ("value",)
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("value", _InputUnion),
    ]


def _user32() -> ctypes.CDLL:
    lib = _library("user32")
    lib.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_Input), ctypes.c_int]
    lib.SendInput.restype = ctypes.c_uint
    lib.GetSystemMetrics.argtypes = [ctypes.c_int]
    lib.GetSystemMetrics.restype = ctypes.c_int
    return lib


def _screen_size() -> tuple[int, int]:
    """主屏幕尺寸（像素）。"""
    user32 = _user32()
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def _send(inputs: list[_Input]) -> None:
    """把一批输入一次性送出去。"""
    if not inputs:
        return
    user32 = _user32()
    buffer = (_Input * len(inputs))(*inputs)
    count = user32.SendInput(len(inputs), buffer, ctypes.sizeof(_Input))
    if count != len(inputs):
        raise ComputerError("SendInput did not accept the whole batch", reason="input_failed")


def parse_key_combo(key: str) -> list[str]:
    """把 ``"ctrl+s"`` 这样的组合键拆成 ``["ctrl", "s"]``。

    - 分隔符是 ``+``；``"ctrl++"``（加号键）用 ``"ctrl+plus"`` 表达。
    - 全部小写化。
    - 最多 :data:`MAX_MODIFIERS` 个修饰键（``ctrl`` / ``alt`` / ``shift`` /
      ``win``），其余是主键。
    """
    parts = [part.strip().lower() for part in key.split("+")]
    parts = [part for part in parts if part]
    if not parts:
        raise ComputerError("empty key combination", reason="invalid_key")
    modifiers = [part for part in parts[:-1] if part in {"ctrl", "control", "alt", "shift", "win", "lwin", "rwin"}]
    if len(modifiers) > MAX_MODIFIERS:
        raise ComputerError("too many modifiers in the key combination", reason="invalid_key")
    if len(parts) - len(modifiers) != 1:
        raise ComputerError("a key combination must have exactly one main key", reason="invalid_key")
    main = parts[-1]
    if main not in _VIRTUAL_KEYS and len(main) != 1:
        raise ComputerError(f"unknown key: {main}", reason="invalid_key")
    return parts


def _modifier_vk(name: str) -> int:
    if name in {"ctrl", "control"}:
        return _VK_CONTROL
    if name == "alt":
        return _VK_MENU
    if name == "shift":
        return _VK_SHIFT
    if name in {"win", "lwin"}:
        return _VK_LWIN
    return _VK_RWIN


def _keyboard_input(vk: int, scan: int, flags: int) -> _Input:
    event = _Input()
    event.type = _INPUT_KEYBOARD
    event.ki.wVk = vk
    event.ki.wScan = scan
    event.ki.dwFlags = flags
    event.ki.time = 0
    event.ki.dwExtraInfo = None
    return event


def _mouse_input(flags: int, dx: int = 0, dy: int = 0) -> _Input:
    event = _Input()
    event.type = _INPUT_MOUSE
    event.mi.dx = dx
    event.mi.dy = dy
    event.mi.mouseData = 0
    event.mi.dwFlags = flags
    event.mi.time = 0
    event.mi.dwExtraInfo = None
    return event


def move_cursor(x: int, y: int) -> None:
    """把鼠标指针移到屏幕坐标 ``(x, y)``。

    坐标超出屏幕范围直接报错——一个越界的坐标会被归一化到屏幕边缘，
    结果是「点在了别处」，比报错糟得多。
    """
    _require_windows()
    width, height = _screen_size()
    if not (0 <= x < width and 0 <= y < height):
        raise ComputerError(f"coordinates out of screen bounds: ({x}, {y})", reason="out_of_bounds")
    normalized_x = int(x * _ABSOLUTE_MAX / max(1, width - 1))
    normalized_y = int(y * _ABSOLUTE_MAX / max(1, height - 1))
    flags = _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
    _send([_mouse_input(flags, normalized_x, normalized_y)])


def click(
    x: int | None = None,
    y: int | None = None,
    *,
    button: str = "left",
    double: bool = False,
) -> None:
    """点击鼠标。

    :param x: 横坐标；``None`` 表示在当前位置点击。
    :param y: 纵坐标；``None`` 表示在当前位置点击。
    :param button: ``"left"`` / ``"right"`` / ``"middle"``。
    :param double: 是否双击。
    """
    _require_windows()
    if x is not None or y is not None:
        if x is None or y is None:
            raise ComputerError("x and y must be given together", reason="invalid_arguments")
        move_cursor(x, y)
    down, up = {
        "left": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
        "right": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
        "middle": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
    }.get(button, (None, None))
    if down is None or up is None:
        raise ComputerError(f"unknown mouse button: {button}", reason="invalid_arguments")
    if double:
        # 双击 = 两次按下抬起，且两次之间要有间隔：系统靠**时间差**判定双击，
        # 一次性把四个事件塞进同一批输入会被当成两次单击。
        _send([_mouse_input(down), _mouse_input(up)])
        time.sleep(0.05)
        _send([_mouse_input(down), _mouse_input(up)])
        return
    _send([_mouse_input(down), _mouse_input(up)])


def type_text(text: str) -> None:
    """逐字符输入文本（支持中文与任意 Unicode）。

    用 ``KEYEVENTF_UNICODE`` 直接送码位：不受输入法与键盘布局影响。
    """
    _require_windows()
    if not text:
        return
    events: list[_Input] = []
    for character in text:
        code = ord(character)
        if code > 0xFFFF:
            # 非 BMP 字符（emoji 等）要拆成 UTF-16 代理对分别送出。
            code -= 0x10000
            high = 0xD800 + (code >> 10)
            low = 0xDC00 + (code & 0x3FF)
            for unit in (high, low):
                events.append(_keyboard_input(0, unit, _KEYEVENTF_UNICODE))
                events.append(_keyboard_input(0, unit, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP))
            continue
        events.append(_keyboard_input(0, code, _KEYEVENTF_UNICODE))
        events.append(_keyboard_input(0, code, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP))
    _send(events)


def press_key(key: str) -> None:
    """按下并松开一个键或组合键（``"ctrl+s"``、``"alt+tab"``、``"enter"``…）。"""
    _require_windows()
    parts = parse_key_combo(key)
    modifiers = [part for part in parts[:-1] if part in {"ctrl", "control", "alt", "shift", "win", "lwin", "rwin"}]
    main = parts[-1]

    events: list[_Input] = []
    for modifier in modifiers:
        events.append(_keyboard_input(_modifier_vk(modifier), 0, 0))
    virtual_key = _VIRTUAL_KEYS.get(main)
    if virtual_key is not None:
        events.append(_keyboard_input(virtual_key, 0, 0))
        events.append(_keyboard_input(virtual_key, 0, _KEYEVENTF_KEYUP))
    else:
        # 单个字符（字母 / 数字 / 符号）走 Unicode 通道。
        code = ord(main)
        events.append(_keyboard_input(0, code, _KEYEVENTF_UNICODE))
        events.append(_keyboard_input(0, code, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP))
    for modifier in reversed(modifiers):
        events.append(_keyboard_input(_modifier_vk(modifier), 0, _KEYEVENTF_KEYUP))
    _send(events)


__all__ = [
    "MAX_MODIFIERS",
    "click",
    "move_cursor",
    "parse_key_combo",
    "press_key",
    "type_text",
]
