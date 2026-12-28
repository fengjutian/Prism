"""父进程侧操控崩溃注入子进程的工具。

放在这里是因为两个测试都要用：崩溃一致性（自己写的）和业务并发
（模拟另一个 worker 抢断点）。子进程本体是 `crash_child.py`。
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from app.services.agents.recovery import task_recovery

BACKEND_DIR = Path(__file__).resolve().parents[2]
CHILD_SCRIPT = Path(__file__).resolve().parent / "crash_child.py"


def start_child(spec: dict[str, Any]) -> subprocess.Popen[str]:
    """启动崩溃注入子进程。

    环境变量整体继承：DATABASE_URL 指向的就是当前测试库，子进程必须写进
    同一个库，否则测的就不是「同一个库被强杀」了。
    """

    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND_DIR)
    env["PYTHONUNBUFFERED"] = "1"
    return subprocess.Popen(
        [sys.executable, str(CHILD_SCRIPT), json.dumps(spec)],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def await_ready(proc: subprocess.Popen[str], timeout: float = 30.0) -> dict[str, str]:
    """等子进程报告「写完了」，返回它打印的那一行解析出来的字段。

    这是有上限的等待：子进程先提交、再打印 READY，所以读到这一行时
    库里的状态已经确定。不设上限的话，子进程起不来时会一直挂着。
    """

    captured: list[str] = []

    def reader() -> None:
        if proc.stdout is not None:
            captured.append(proc.stdout.readline())

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive() and captured, "崩溃注入子进程没有在预期时间内就绪"
    return dict(item.split("=", 1) for item in captured[0].split() if "=" in item)


def kill_now(proc: subprocess.Popen[str], pid: int) -> None:
    """强杀 worker。

    pid 是 **worker 自己报的 PID**，不是 Popen 的 pid：Windows 上 venv 的
    python.exe 只是一个转发器（uv 建的 venv），Popen 拿到的是转发器的
    PID，真正干活的解释器是它的子进程。断点里记的是 worker 自己的 PID，
    判定「已死」也必须用它。

    Windows 上还要把进程树一起杀掉：转发器不退出，它手里那个 worker 的
    句柄就不会释放，worker 的 PID 会一直留在系统 PID 表里。
    """

    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        os.kill(pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=15)
    if os.name == "nt":
        # 父进程手里还握着一个句柄；不放掉的话 PID 不会从系统 PID 表里消失。
        handle = getattr(proc, "_handle", None)
        if handle is not None:
            with contextlib.suppress(Exception):
                handle.Close()


def await_dead(host: str, pid: int, timeout: float = 15.0) -> bool:
    """等系统确认这个 PID 已经死了。"""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if task_recovery.dead_worker(host, pid):
            return True
        time.sleep(0.05)
    return False


def dead_pid(host: str) -> int:
    """返回一个确定已经不存在的 PID。

    `dead_worker` 用它判断「原来的 worker 已经没了」。不能随便写个数字：
    那个 PID 可能正好存在。
    """

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=30)
    if os.name == "nt":
        handle = getattr(proc, "_handle", None)
        if handle is not None:
            with contextlib.suppress(Exception):
                handle.Close()
    assert await_dead(host, proc.pid), f"pid {proc.pid} 应当已经不可用"
    return proc.pid
