"""崩溃注入用的子进程入口。

它扮演「拿着断点的 worker」：按父进程指定的模式往同一个库里写东西，
写完（提交，或者故意不提交）就打印 READY，然后一直挂着，
直到父进程把它强杀。

不是 test_*.py，pytest 不会收集它。父进程用
`tests/fixtures/crash_process.py` 启动它。

用法::

    python crash_child.py '{"run_id": "run_x", "mode": "claim"}'

模式：

* ``claim``：把这个断点的 owner 换成自己并提交（模拟另一个 worker 接管了断点）。
* ``uncommitted``：写一条事件但不提交（模拟崩在事务中途）。
* ``committed``：提交三条事件（模拟崩在提交之后）。
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Run, RunEvent
from app.services.agents.recovery.task_recovery import MARK

CLAIM = "claim"
UNCOMMITTED = "uncommitted"
COMMITTED = "committed"
PROBE_SEQ = 9000


def _claim(db, run_id: str) -> None:
    """把这个断点的 owner 换成自己——另一个 worker 接管断点时做的就是这个。"""

    run = db.get(Run, run_id)
    assert run is not None
    checkpoint = [dict(message) for message in (run.checkpoint or [])]
    first = checkpoint[0]
    marker = dict(first.get(MARK) or {})
    marker["pid"] = os.getpid()
    marker["host"] = socket.gethostname()
    first[MARK] = marker
    checkpoint[0] = first
    run.checkpoint = checkpoint
    run.status = "running"
    run.finished_at = None
    db.commit()


def _uncommitted(db, run_id: str) -> None:
    """写入事件但不提交：崩在这里等于整个事务回滚。"""

    db.add(RunEvent(run_id=run_id, seq=PROBE_SEQ, type="task.probe", payload={"half": True}))
    db.flush()


def _committed(db, run_id: str) -> None:
    for offset in range(3):
        db.add(
            RunEvent(
                run_id=run_id,
                seq=PROBE_SEQ + offset,
                type="task.probe",
                payload={"offset": offset},
            )
        )
    db.commit()


def main() -> int:
    spec = json.loads(sys.argv[1])
    run_id = str(spec["run_id"])
    mode = str(spec["mode"])
    db = SessionLocal()
    try:
        if mode == CLAIM:
            _claim(db, run_id)
        elif mode == UNCOMMITTED:
            _uncommitted(db, run_id)
        elif mode == COMMITTED:
            _committed(db, run_id)
        else:
            raise SystemExit(f"未知模式：{mode}")
        # READY 之后父进程就会开杀：此时库里的状态必须已经确定。
        print(f"READY pid={os.getpid()} db={settings.database_url}", flush=True)
        while True:
            time.sleep(3600)
    finally:
        # 只有正常退出才会走到这里；被强杀时连接由操作系统回收。
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
