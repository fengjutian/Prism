"""崩溃一致性：worker 被强杀之后，库里不能留半条数据，断点必须还能被接管。

这里不模拟「进程优雅退出」，而是直接强杀（POSIX 的 SIGKILL、
Windows 的 taskkill /F）——只有这样才覆盖得到「事务写到一半进程就没了」
这条路径。优雅退出会把该提交的都提交、该回滚的都回滚，问题恰恰出在
两者之间。

三个断言点对应三种真实后果：

* 未提交的事务不能留下半条事件（否则事件流里会出现无主的碎片）。
* 已提交的事件不能丢（否则断线续传的游标会跳过一段）。
* 断点被另一个进程领取后，那个进程再崩，断点依然能被第三方接管
  （否则这次运行永远卡在「运行中」）。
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

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal, engine
from app.models.entities import Run, RunEvent
from app.services.agents import task_recovery
from tests.fixtures.checkpoint_run import capture_checkpoint, restore_running

BACKEND_DIR = Path(__file__).resolve().parents[2]
CHILD_SCRIPT = Path(__file__).resolve().parent / "crash_child.py"
PROBE_SEQ = 9000


def _start_child(spec: dict[str, Any]) -> subprocess.Popen[str]:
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


def _await_ready(proc: subprocess.Popen[str], timeout: float = 30.0) -> None:
    """等子进程报告「写完了」。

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


def _kill_now(proc: subprocess.Popen[str]) -> None:
    """强杀子进程，并让它的 PID 真正从系统 PID 表里消失。"""

    pid = proc.pid
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        os.kill(pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=15)
    if os.name == "nt":
        # 进程退出后，句柄没释放的话 PID 还在系统 PID 表里，
        # dead_worker 仍能 OpenProcess 到它，判不出「已经死了」。
        handle = getattr(proc, "_handle", None)
        if handle is not None:
            with contextlib.suppress(Exception):
                handle.Close()


def _await_dead(host: str, pid: int, timeout: float = 15.0) -> bool:
    """等系统确认这个 PID 已经死了。"""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if task_recovery.dead_worker(host, pid):
            return True
        time.sleep(0.05)
    return False


def _integrity_check() -> str:
    with engine.connect() as connection:
        return str(connection.execute(text("PRAGMA integrity_check")).scalar_one())


def test_uncommitted_transaction_leaves_no_half_written_event(client, conversation, monkeypatch):
    """崩在事务中途：不能留下半条事件。"""

    run_id, _checkpoint, _iteration = capture_checkpoint(client, conversation, monkeypatch)
    proc = _start_child({"run_id": run_id, "mode": "uncommitted"})
    try:
        _await_ready(proc)
        _kill_now(proc)
    finally:
        with contextlib.suppress(Exception):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(timeout=10)

    with SessionLocal() as db:
        leftovers = db.query(RunEvent).filter(RunEvent.run_id == run_id, RunEvent.seq == PROBE_SEQ).all()
    assert leftovers == [], f"未提交的事件不该留下：{[row.id for row in leftovers]}"
    assert _integrity_check() == "ok"


def test_committed_events_survive_a_hard_kill(client, conversation, monkeypatch):
    """崩在提交之后：已提交的事件一条都不能少。"""

    run_id, _checkpoint, _iteration = capture_checkpoint(client, conversation, monkeypatch)
    proc = _start_child({"run_id": run_id, "mode": "committed"})
    try:
        _await_ready(proc)
        _kill_now(proc)
    finally:
        with contextlib.suppress(Exception):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(timeout=10)

    with SessionLocal() as db:
        rows = (
            db.query(RunEvent)
            .filter(RunEvent.run_id == run_id, RunEvent.seq >= PROBE_SEQ)
            .order_by(RunEvent.seq)
            .all()
        )
    assert [row.seq for row in rows] == [PROBE_SEQ, PROBE_SEQ + 1, PROBE_SEQ + 2]
    assert [row.payload for row in rows] == [{"offset": 0}, {"offset": 1}, {"offset": 2}]
    assert _integrity_check() == "ok"


def test_checkpoint_claimed_by_a_killed_worker_is_still_recoverable(client, conversation, monkeypatch):
    """接管断点的 worker 崩了：这个断点必须还能被接管，否则运行永远卡住。"""

    run_id, checkpoint, iteration = capture_checkpoint(client, conversation, monkeypatch)
    restore_running(run_id, checkpoint, iteration)

    proc = _start_child({"run_id": run_id, "mode": "claim"})
    try:
        _await_ready(proc)
        child_pid = proc.pid
        _kill_now(proc)
    finally:
        with contextlib.suppress(Exception):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(timeout=10)

    host = ""
    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row is not None
        marker = (row.checkpoint or [{}])[0].get("_safe_model_boundary", {})
        host = str(marker.get("host", ""))
        assert marker.get("pid") == child_pid, "子进程应当已经把这个断点领走了"
        # 领取不能把断点内容吃掉：消息列表和轮次都还在。
        assert row.checkpoint is not None and len(row.checkpoint) >= 1
        assert row.checkpoint_iteration == iteration
        assert row.status == "running"

    assert _integrity_check() == "ok"
    assert _await_dead(host, child_pid), f"pid {child_pid} 应当已经被判定为死亡"

    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row is not None
        assert task_recovery.recoverable(row), "worker 崩了之后这个断点必须还能被接管"

    response = client.post(f"/api/v1/conversations/{conversation['id']}/runs/{run_id}/recover")
    assert response.status_code == 200, response.text
    assert response.json() == {"state": "succeeded"}

    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row is not None
        assert row.status == "succeeded"
        recovered = (
            db.query(RunEvent).filter(RunEvent.run_id == run_id, RunEvent.type == "run.recovered").all()
        )
    assert len(recovered) == 1, "接管只能发生一次"
