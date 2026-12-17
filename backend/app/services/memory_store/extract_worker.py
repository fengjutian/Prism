"""后台提炼：捕获之后按会话增量提炼，不占对话热路径。

线程模型：一条有界队列 + 一个 daemon worker。``enqueue`` 只入队（失败即丢，
不阻塞回复）；worker 自己开 Session、自己走网关结算，失败只记日志。
``drain()`` 给测试用：等队列清空。
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
from typing import Any

from prism_memory import MemoryService

from app.db.session import SessionLocal
from app.services.memory_store.library import open_memory
from app.services.memory_store.llm import GatewayLLMClient

logger = logging.getLogger(__name__)

_QUEUE: queue.Queue[tuple[str, str | None, str, str, str, str] | None] = queue.Queue(maxsize=200)
_WORKER: threading.Thread | None = None
_LOCK = threading.Lock()


def run_extraction(
    *,
    tenant_id: str,
    agent_id: str | None,
    session_id: str,
    model: str,
    key_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """同步提炼一次会话；调用方负责线程（worker 或测试）。"""
    with SessionLocal() as db:
        client = GatewayLLMClient(
            db,
            tenant_id=tenant_id,
            agent_id=agent_id,
            model=model,
            key_id=key_id,
            user_id=user_id,
        )
        with open_memory(tenant_id, agent_id) as memory:
            return MemoryService(memory, llm=client).extract(session_id)


def _loop() -> None:
    while True:
        job = _QUEUE.get()
        if job is None:  # 退出哨兵
            _QUEUE.task_done()
            return
        tenant_id, agent_id, session_id, model, key_id, user_id = job
        try:
            result = run_extraction(
                tenant_id=tenant_id,
                agent_id=agent_id,
                session_id=session_id,
                model=model,
                key_id=key_id,
                user_id=user_id,
            )
            logger.info(
                "memory extract done",
                extra={"fields": {k: result.get(k) for k in ("candidates", "promoted", "failure_reason")}},
            )
        except Exception:
            logger.warning("memory extract failed", exc_info=True)
        finally:
            _QUEUE.task_done()


def _ensure_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_loop, name="memory-extract", daemon=True)
            _WORKER.start()


def enqueue(
    *,
    tenant_id: str,
    agent_id: str | None,
    session_id: str,
    model: str,
    key_id: str = "",
    user_id: str = "",
) -> bool:
    """入队一次提炼；队列满就丢（并记一条日志），绝不阻塞回复。"""
    _ensure_worker()
    try:
        _QUEUE.put_nowait((tenant_id, agent_id, session_id, model, key_id, user_id))
    except queue.Full:
        logger.warning("memory extract queue full; dropping session %s", session_id)
        return False
    return True


def drain(timeout: float = 60.0) -> None:
    """等队列里的任务全部完成（测试用）。"""
    deadline = threading.Event()
    timer = threading.Timer(timeout, deadline.set)
    timer.daemon = True
    timer.start()
    try:
        while _QUEUE.unfinished_tasks:
            if deadline.wait(0.05):
                raise TimeoutError("memory extract queue did not drain in time")
    finally:
        timer.cancel()


def reset() -> None:
    """测试之间清空队列、停掉 worker。"""
    global _WORKER
    while True:
        try:
            _QUEUE.get_nowait()
            _QUEUE.task_done()
        except queue.Empty:
            break
    with _LOCK:
        worker = _WORKER
        _WORKER = None
    if worker is not None and worker.is_alive():
        with contextlib.suppress(queue.Full):
            _QUEUE.put_nowait(None)
        worker.join(timeout=5)
