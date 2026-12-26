"""桌面窗口枚举：Win32 ``user32``。

为什么要自己调 Win32：Agent 要知道「用户现在在哪个窗口里干活」，才能把
「在记事本里粘贴这段话」这样的意图落到正确的位置上。窗口标题是这件事的
唯一可靠线索（进程名不行：同一个应用可以开好几个窗口）。

只读，不改任何东西：这里只调用 ``EnumWindows`` / ``GetWindowTextW`` 一类查询接口。

**非 Windows 平台优雅降级**：模块可以照常 import，所有对外入口抛
:class:`~app.services.computer.NotSupportedError`，而不是让 ``ctypes`` 在
import 阶段就崩掉（CI 是 Ubuntu 裸 runner）。

实现上的两个坑：

1. ``ctypes.WinDLL`` / ``ctypes.WINFUNCTYPE`` 只在 Windows 上存在，直接引用
   在 Linux 上会 ``AttributeError``。所以这里用 ``getattr`` 取，并保留
   ``CDLL`` / ``CFUNCTYPE`` 作为退化值——反正非 Windows 分支根本走不到。
2. ``EnumWindows`` 的回调是 C 回调：**回调里抛异常会被 ctypes 吞掉**（只打印
   一行 traceback，回调返回 0 就等于中断枚举）。所以回调体必须自己兜住异常。
"""

from __future__ import annotations

import ctypes
import os
from collections.abc import Callable
from typing import TypedDict

from app.services.computer import NotSupportedError

#: ``WinDLL`` / ``WINFUNCTYPE`` 只在 Windows 上存在；非 Windows 用 ``CDLL`` /
#: ``CFUNCTYPE`` 兜底（那些分支会在入口处先抛 NotSupportedError，走不到这里）。
_LIBRARY_LOADER: Callable[..., ctypes.CDLL] = getattr(ctypes, "WinDLL", ctypes.CDLL)
_CALLBACK_FACTORY: Callable[..., type[ctypes._FuncPointer]] = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

#: ``EnumWindows`` 回调原型：``BOOL CALLBACK(HWND, LPARAM)``。
_ENUM_PROC = _CALLBACK_FACTORY(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)

#: 窗口标题的最长长度。Windows 本身允许更长，但取窗口标题是为了定位目标，
#: 几百个字符已经足够区分，且能避免把超长标题整段塞进模型的上下文。
_TITLE_BUFFER_SIZE = 512


class WindowRect(TypedDict):
    """窗口在虚拟桌面坐标系里的位置与尺寸。"""

    x: int
    y: int
    width: int
    height: int


class WindowInfo(TypedDict):
    """一个顶层窗口的快照。"""

    handle: int
    title: str
    class_name: str
    pid: int
    rect: WindowRect
    foreground: bool


def _require_windows() -> None:
    """非 Windows 平台：明确说「不支持」，不要让底层 API 抛晦涩的异常。"""
    if os.name != "nt":
        raise NotSupportedError("窗口枚举只在 Windows 上可用")


def _library(name: str) -> ctypes.CDLL:
    """加载 Win32 库。``use_last_error=True`` 才能拿到 ``GetLastError()``。"""
    return _LIBRARY_LOADER(name, use_last_error=True)


def _user32() -> ctypes.CDLL:
    """``user32.dll`` 句柄，参数与返回类型在这里声明一次。

    ctypes 默认把整数参数当 32 位传，句柄在 64 位上是 64 位——不声明
    ``argtypes`` 的话句柄会被截断，指向随机地址。
    """
    lib = _library("user32")
    lib.EnumWindows.argtypes = [_ENUM_PROC, ctypes.c_ssize_t]
    lib.EnumWindows.restype = ctypes.c_bool
    lib.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    lib.GetWindowTextW.restype = ctypes.c_int
    lib.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    lib.GetClassNameW.restype = ctypes.c_int
    lib.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    lib.GetWindowThreadProcessId.restype = ctypes.c_uint32
    lib.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.GetWindowRect.restype = ctypes.c_bool
    lib.GetForegroundWindow.argtypes = []
    lib.GetForegroundWindow.restype = ctypes.c_void_p
    lib.IsWindow.argtypes = [ctypes.c_void_p]
    lib.IsWindow.restype = ctypes.c_bool
    lib.IsWindowVisible.argtypes = [ctypes.c_void_p]
    lib.IsWindowVisible.restype = ctypes.c_bool
    return lib


class _Rect(ctypes.Structure):
    """Win32 ``RECT``：四个 32 位有符号整数。"""

    _fields_ = [
        ("left", ctypes.c_int32),
        ("top", ctypes.c_int32),
        ("right", ctypes.c_int32),
        ("bottom", ctypes.c_int32),
    ]


def _window_title(user32: ctypes.CDLL, handle: int) -> str:
    buf = ctypes.create_unicode_buffer(_TITLE_BUFFER_SIZE)
    user32.GetWindowTextW(ctypes.c_void_p(handle), buf, _TITLE_BUFFER_SIZE)
    return buf.value


def _window_class(user32: ctypes.CDLL, handle: int) -> str:
    buf = ctypes.create_unicode_buffer(_TITLE_BUFFER_SIZE)
    user32.GetClassNameW(ctypes.c_void_p(handle), buf, _TITLE_BUFFER_SIZE)
    return buf.value


def _window_pid(user32: ctypes.CDLL, handle: int) -> int:
    pid = ctypes.c_uint32(0)
    user32.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(pid))
    return int(pid.value)


def _window_rect(user32: ctypes.CDLL, handle: int) -> WindowRect:
    rect = _Rect()
    user32.GetWindowRect(ctypes.c_void_p(handle), ctypes.byref(rect))
    return {
        "x": int(rect.left),
        "y": int(rect.top),
        "width": int(rect.right) - int(rect.left),
        "height": int(rect.bottom) - int(rect.top),
    }


def _describe(user32: ctypes.CDLL, handle: int, foreground: int) -> WindowInfo:
    return {
        "handle": handle,
        "title": _window_title(user32, handle),
        "class_name": _window_class(user32, handle),
        "pid": _window_pid(user32, handle),
        "rect": _window_rect(user32, handle),
        "foreground": handle == foreground,
    }


def list_windows(*, visible_only: bool = True) -> list[WindowInfo]:
    """枚举本机顶层窗口。

    ``visible_only=True``（默认）只返回**可见且有标题**的窗口：没有标题的多是
    不可见的辅助窗口（工具提示、阴影窗口），它们对「用户在哪个窗口里干活」
    没有贡献，却会稀释模型的判断。

    排序：按 ``EnumWindows`` 的返回顺序（Z 序），即从最上层到最下层。
    """
    _require_windows()
    user32 = _user32()
    foreground = int(user32.GetForegroundWindow() or 0)
    handles: list[int] = []

    @_ENUM_PROC
    def _collect(handle: int, _lparam: int) -> int:
        # C 回调里抛异常会被 ctypes 吞掉并中断枚举，所以这里必须兜住。
        try:
            handles.append(handle)
        except Exception:  # pragma: no cover - 防御性分支，append 不会真的失败
            return 0
        return 1

    user32.EnumWindows(_collect, 0)

    windows: list[WindowInfo] = []
    for handle in handles:
        if visible_only and not user32.IsWindowVisible(ctypes.c_void_p(handle)):
            continue
        info = _describe(user32, handle, foreground)
        if visible_only and not info["title"]:
            continue
        windows.append(info)
    return windows


def window_title(handle: int) -> str:
    """取单个窗口的标题；窗口不存在时返回空字符串。"""
    _require_windows()
    user32 = _user32()
    if not user32.IsWindow(ctypes.c_void_p(handle)):
        return ""
    return _window_title(user32, handle)


def foreground_window() -> WindowInfo | None:
    """当前前台窗口；没有前台窗口（例如锁屏）时返回 ``None``。"""
    _require_windows()
    user32 = _user32()
    handle = int(user32.GetForegroundWindow() or 0)
    if not handle:
        return None
    return _describe(user32, handle, handle)


def window_rect(handle: int) -> WindowRect:
    """单个窗口的位置与尺寸。窗口不存在时返回零尺寸矩形。"""
    _require_windows()
    user32 = _user32()
    if not user32.IsWindow(ctypes.c_void_p(handle)):
        return {"x": 0, "y": 0, "width": 0, "height": 0}
    return _window_rect(user32, handle)


__all__ = [
    "WindowInfo",
    "WindowRect",
    "foreground_window",
    "list_windows",
    "window_rect",
    "window_title",
]
