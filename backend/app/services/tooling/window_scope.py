"""Opt-in Win32 window geometry; no global enumeration, input injection or clipboard access."""

import ctypes
import os
import time

from app.core.errors import AppError, ErrorCode
from app.services.tooling.developer_catalog import WINDOWS

try:
    import psutil
    import win32api
    import win32gui
    import win32process
except ImportError:
    psutil = win32api = win32gui = win32process = None


def _pin(agent):
    owner, pid, started, hwnd = os.environ.get("PRISM_BOUND_WINDOW", "").rsplit(":", 3)
    if not agent or owner != agent or not win32gui:
        raise ValueError
    pid, hwnd = int(pid), int(hwnd)
    if pid <= 0 or hwnd <= 0 or not win32gui.IsWindow(hwnd) or win32gui.GetAncestor(hwnd, 2) != hwnd:
        raise ValueError
    if win32process.GetWindowThreadProcessId(hwnd)[1] != pid or int(
        psutil.Process(pid).create_time() * 1000
    ) != int(started):
        raise ValueError
    return pid, hwnd


def enabled(agent):
    try:
        _pin(agent)
        return True
    except Exception:
        return False


def _children(pid, hwnd, cls):
    rows = []

    def collect(child, _):
        if len(rows) >= 128:
            return True
        if win32process.GetWindowThreadProcessId(child)[1] != pid:
            return True
        kind = win32gui.GetClassName(child)
        if not cls or cls == kind:
            rows.append(
                {
                    "class": kind,
                    "id": child,
                    "parent": win32gui.GetParent(child),
                    "rect": win32gui.GetWindowRect(child),
                    "enabled": bool(win32gui.IsWindowEnabled(child)),
                }
            )
        return True

    win32gui.EnumChildWindows(hwnd, collect, None)
    return rows


def execute(agent, name, a):
    if not enabled(agent) or name not in WINDOWS or a.get("binding") != os.environ["PRISM_BOUND_WINDOW"]:
        raise AppError(ErrorCode.POLICY_DENIED, "未绑定可用的 Windows 窗口或审批配置无效", status_code=403)
    try:
        pid, h = _pin(agent)
        op = name.split(".")[1]
        if op in {"controls", "find_control", "wait_control"}:
            end = time.monotonic() + 3
            while True:
                _pin(agent)
                rows = _children(pid, h, a.get("class_name"))
                if rows or op != "wait_control" or time.monotonic() >= end:
                    return {"controls": rows}
                time.sleep(0.1)
        left, top, right, bottom = win32gui.GetWindowRect(h)
        if op == "window_info":
            return {
                "class": win32gui.GetClassName(h),
                "bounds": [left, top, right, bottom],
                "visible": bool(win32gui.IsWindowVisible(h)),
                "foreground": win32gui.GetForegroundWindow() == h,
            }
        monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(h, 2))
        x, y, r, b = monitor["Work"]
        if op == "dpi":
            return {
                "monitor": monitor["Monitor"],
                "work": monitor["Work"],
                "dpi": ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(h)),
            }
        _pin(agent)
        if op == "focus":
            win32gui.SetForegroundWindow(h)
            if win32gui.GetForegroundWindow() != h:
                raise ValueError
        elif op in {"maximize", "minimize", "restore"}:
            if not ctypes.windll.user32.ShowWindowAsync(
                ctypes.c_void_p(h), {"maximize": 3, "minimize": 6, "restore": 9}[op]
            ):
                raise ValueError
        else:
            w, height = right - left, bottom - top
            if op == "resize":
                w, height = a["width"], a["height"]
            elif op == "move":
                left, top = a["x"], a["y"]
            elif op == "tile":
                w, height = (r - x) // 2, b - y
                left, top = (x if a["side"] == "left" else r - w), y
            elif op == "center":
                left, top = (x + r - w) // 2, (y + b - height) // 2
            else:
                raise ValueError
            left, top = max(x, min(r - w, left)), max(y, min(b - height, top))
            win32gui.SetWindowPos(h, 0, left, top, min(w, r - x), min(height, b - y), 0x4014)
        return {"requested": op}
    except Exception as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "窗口操作未完成，请检查绑定和窗口状态。", status_code=422
        ) from exc
