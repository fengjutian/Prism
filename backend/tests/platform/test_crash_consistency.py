"""崩溃一致性：worker 被强杀之后，库里不能留半条数据，断点必须还能被接管。

这里不模拟「进程优雅退出」，而是直接强杀（POSIX 的 SIGKILL、
Windows 的 taskkill /F）——只有这样才覆盖得到「事务写到一半进程就没了」
这条路径。优雅退出会把该提交的都提交、该回滚的都回滚，问题恰恰出在
两者之间。

四个断言点对应四种真实后果：

* 未提交的事务不能留下半条事件（否则事件流里会出现无主的碎片）。
* 已提交的事件不能丢（否则断线续传的游标会跳过一段）。
* 活着的 worker 不能被判成死了（否则断点会被第二个 worker 抢走）。
* 断点被另一个进程领取后，那个进程再崩，断点依然能被第三方接管
  （否则这次运行永远卡在「运行中」）。
"""

from __future__ import annotations

import contextlib
import socket

from sqlalchemy import text

from app.db.session import SessionLocal, engine
from app.models.entities import Run, RunEvent
from app.services.agents.recovery import task_recovery
from tests.fixtures.checkpoint_run import (
    capture_checkpoint,
    capture_timeout_checkpoint,
    install_recovery_provider,
    restore_running,
)
from tests.fixtures.crash_process import await_dead, await_ready, kill_now, start_child

PROBE_SEQ = 9000


def _integrity_check() -> str:
    with engine.connect() as connection:
        return str(connection.execute(text("PRAGMA integrity_check")).scalar_one())


def _stop(proc) -> None:
    with contextlib.suppress(Exception):
        proc.kill()
    with contextlib.suppress(Exception):
        proc.wait(timeout=10)


def test_uncommitted_transaction_leaves_no_half_written_event():
    """崩在事务中途：不能留下半条事件。"""

    # 事件表与 runs 没有外键，这里只关心事务原子性，用一个合成的 run_id 即可。
    run_id = "run_crash_probe"
    proc = start_child({"run_id": run_id, "mode": "uncommitted"})
    try:
        ready = await_ready(proc)
        kill_now(proc, int(ready["pid"]))
    finally:
        _stop(proc)

    with SessionLocal() as db:
        leftovers = db.query(RunEvent).filter(RunEvent.run_id == run_id, RunEvent.seq == PROBE_SEQ).all()
    assert leftovers == [], f"未提交的事件不该留下：{[row.id for row in leftovers]}"
    assert _integrity_check() == "ok"


def test_committed_events_survive_a_hard_kill():
    """崩在提交之后：已提交的事件一条都不能少。"""

    run_id = "run_crash_probe"
    proc = start_child({"run_id": run_id, "mode": "committed"})
    try:
        ready = await_ready(proc)
        kill_now(proc, int(ready["pid"]))
    finally:
        _stop(proc)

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


def test_dead_worker_tells_a_running_worker_from_a_killed_one():
    """活着的 worker 不能被误判成死了：否则断点会被第二个 worker 抢走。"""

    host = socket.gethostname()
    proc = start_child({"run_id": "run_crash_probe", "mode": "committed"})
    try:
        ready = await_ready(proc)
        pid = int(ready["pid"])
        assert not task_recovery.dead_worker(host, pid), "还活着的 worker 不能被判成已经死了"
        kill_now(proc, pid)
        assert await_dead(host, pid), "被杀掉的 worker 必须被判成已经死了"
    finally:
        _stop(proc)


def test_checkpoint_claimed_by_a_killed_worker_is_still_recoverable(client, conversation, monkeypatch):
    """接管断点的 worker 崩了：这个断点必须还能被接管，否则运行永远卡住。"""

    run_id, checkpoint, iteration = capture_checkpoint(client, conversation, monkeypatch)
    restore_running(run_id, checkpoint, iteration)
    install_recovery_provider(monkeypatch)

    proc = start_child({"run_id": run_id, "mode": "claim"})
    try:
        ready = await_ready(proc)
        child_pid = int(ready["pid"])
        kill_now(proc, child_pid)
    finally:
        _stop(proc)

    host = ""
    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row is not None
        marker = (row.checkpoint or [{}])[0].get("_safe_model_boundary", {})
        host = str(marker.get("host", ""))
        assert marker.get("pid") == child_pid, f"子进程应当已经把这个断点领走了（{ready}）"
        # 领取不能把断点内容吃掉：消息列表和轮次都还在。
        assert row.checkpoint is not None and len(row.checkpoint) >= 1
        assert row.checkpoint_iteration == iteration
        assert row.status == "running"

    assert _integrity_check() == "ok"
    assert await_dead(host, child_pid), f"pid {child_pid} 应当已经被判定为死亡"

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
        recovered = db.query(RunEvent).filter(RunEvent.run_id == run_id, RunEvent.type == "run.recovered").all()
    assert len(recovered) == 1, "接管只能发生一次"


def test_model_timeout_failure_keeps_a_recoverable_checkpoint(client, conversation, monkeypatch):
    """模型超时不算整轮作废：断点保留，并能从最新安全边界继续。"""

    run_id, checkpoint, iteration = capture_timeout_checkpoint(client, conversation, monkeypatch)
    assert checkpoint is not None and iteration is not None

    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row is not None
        assert row.status == "failed"
        assert row.error_code == "model_timeout"
        assert row.checkpoint is not None
        assert row.checkpoint_iteration == iteration
        assert task_recovery.recoverable(row), "模型超时后保留的断点应当可续跑"

    install_recovery_provider(monkeypatch)
    response = client.post(f"/api/v1/conversations/{conversation['id']}/runs/{run_id}/recover")
    assert response.status_code == 200, response.text
    assert response.json() == {"state": "succeeded"}

    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row is not None
        assert row.status == "succeeded"
        assert row.error_code is None
