"""本地模型下载任务：排队、状态机、失败重试。

**为什么要有队列。** 拉一个 7B 模型可能跑几分钟，HTTP 请求不可能同步等它。
所以「用户点了下载」与「模型真的装好了」必须拆成两件事：

- 接口只做**确定且快**的事：校验模型名、建任务（`pending`）、立刻返回；
- 慢活交给后台 worker：认领任务（`running`）→ 拉模型 → 回写进度 →
  `succeeded` / `failed`。

**任务持久化在库里**（`model_download_jobs` 表，`entities.py` 的
`ModelDownloadJob`）：进程重启后没做完的还在，下一轮轮询接着做。
Octop 的同类实现是内存态（进程重启任务全丢），那是这里刻意不照抄的地方。

**进度回写要节流。** 拉模型时 Ollama 会持续吐进度帧，一帧写一次库的话，
SQLite 的写锁会被反复抢（`services/model_providers/gateway.py` 里
「与调用方共用连接避免抢 SQLite 写锁」是同一个道理）。所以进度**限频**回写：
百分比跳够多或隔够久才写一次。

**租户隔离。** 任务表是 `TenantScoped`：A 租户的任务 B 租户读不到。
但**已装模型目录是机器级的**——Ollama 跑在这台机器上，模型是全租户共享的，
所以「看目录 / 删模型」只给平台超管（见 `api/v1/integrations/model_download.py`）。

**谁在跑。** 进程内轮询（和索引 worker 一个模式）：单实例够用，多实例会
重复处理——这一点在文档里明说，不假装支持。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant, reset_tenant, set_tenant
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.models.entities import ModelDownloadJob, now_utc
from app.services.knowledge_base import onnx_download
from app.services.model_providers.ollama_manager import (
    PullProgress,
    pull_model,
)
from app.services.operations.job_heartbeat import job_heartbeat

logger = logging.getLogger(__name__)

# 任务状态
JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_FAILED = "failed"

# 下载类型。表是通用的（两种下载协议不同，状态机一样），
# 但本轮只实现了 ollama 一条。
KIND_OLLAMA = "ollama"
KIND_ONNX = "onnx"

MAX_ERROR_LENGTH = 500
# 一轮最多消费几个任务（照索引 worker 的做法，别让一个租户把队列占满）。
MAX_JOBS_PER_TICK = 5
# 进度回写节流：百分比跳够多、或隔够久，才写一次库。
PROGRESS_MIN_INTERVAL_SECONDS = 2.0
PROGRESS_MIN_DELTA = 5

ProgressCallback = Callable[[PullProgress], None]
# 拉模型的实现：给模型名一个进度回调。默认走 Ollama；测试注入假的。
Puller = Callable[[str, ProgressCallback], Awaitable[None]]


def enabled() -> bool:
    """这个能力开了吗（默认关）。"""
    return bool(settings.model_download_worker_enabled)


def require_enabled() -> None:
    """开关没开就当功能不存在（404）。

    默认关闭是这个仓的硬约束：新能力不许在没显式打开的情况下改变现有行为。
    """
    if not enabled():
        raise AppError(
            ErrorCode.NOT_FOUND,
            "本地模型下载管理未启用（需要 MODEL_DOWNLOAD_WORKER_ENABLED=true）",
            status_code=404,
        )


class ProgressThrottle:
    """进度回写节流。

    Ollama 拉模型时会持续吐进度帧（有时每秒好几帧）。一帧写一次库，
    SQLite 的写锁就被反复抢——别的写者（运行记录、审计）会排队等它。
    所以：**百分比跳够多**（默认 5）或**隔够久**（默认 2 秒）才写一次。
    """

    def __init__(
        self,
        *,
        min_interval_seconds: float = PROGRESS_MIN_INTERVAL_SECONDS,
        min_delta: int = PROGRESS_MIN_DELTA,
    ) -> None:
        self._min_interval = min_interval_seconds
        self._min_delta = min_delta
        self._last_percent: int | None = None
        self._last_at: float = 0.0

    def should_write(self, percent: int, *, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        value = max(0, min(100, int(percent)))
        if self._last_percent is None:
            self._last_percent = value
            self._last_at = current
            return True
        if value - self._last_percent >= self._min_delta or current - self._last_at >= self._min_interval:
            self._last_percent = value
            self._last_at = current
            return True
        return False


# ---------------------------------------------------------------------------
# 排队 / 查询 / 重试
# ---------------------------------------------------------------------------


def enqueue_download_job(
    db: Session,
    *,
    kind: str = KIND_OLLAMA,
    model_name: str,
) -> ModelDownloadJob:
    """给一个模型排一个下载任务。

    `tenant_id` 走列默认值（`current_tenant`）——任务属于**当前租户**。
    """
    job = ModelDownloadJob(
        kind=kind,
        model_name=model_name,
        status=JOB_PENDING,
        error="",
        progress=0,
    )
    db.add(job)
    db.flush()
    return job


def list_download_jobs(
    db: Session,
    *,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[ModelDownloadJob]:
    """列出**本租户**的下载任务，新的在前。

    租户过滤由 ORM 层统一施加（`app/db/tenancy.py`）：别的租户的任务
    在这里根本查不出来，不需要（也不应该）在这里再手写一遍 where。
    """
    statement = select(ModelDownloadJob).order_by(ModelDownloadJob.created_at.desc(), ModelDownloadJob.id)
    if kind:
        statement = statement.where(ModelDownloadJob.kind == kind)
    if status:
        statement = statement.where(ModelDownloadJob.status == status)
    return list(db.scalars(statement.limit(max(1, limit))).all())


def get_download_job(db: Session, job_id: str) -> ModelDownloadJob | None:
    """按 id 取一个任务。**别的租户取不到**（`db.get` 也受租户过滤保护）。"""
    return db.get(ModelDownloadJob, job_id)


def retry_job(db: Session, job: ModelDownloadJob) -> ModelDownloadJob:
    """把失败的任务重新排队。

    重新排队而不是原地重置 attempts——**重试次数要留着**：
    连着失败三次的任务和第一次就失败的任务，性质不同。
    """
    job.status = JOB_PENDING
    job.error = ""
    job.progress = 0
    job.finished_at = None
    db.flush()
    return job


# ---------------------------------------------------------------------------
# worker
# ---------------------------------------------------------------------------


def _write_progress(db: Session, job_id: str, percent: int) -> None:
    """回写进度（调用方已经限频）。

    **用 worker 自己的会话，不另开连接。** 这里的「调用方」是后台 worker
    本身——HTTP 请求早已返回并提交，不存在一个正攥着写事务的调用方。
    每次写完立刻 commit，**不留未提交事务**：SQLite 的写锁只有一把，
    拖着事务不放会挡住别的写者（同一个道理见 `services/usage_reporting/quota.py`
    的「事务边界」）。
    """
    db.execute(
        update(ModelDownloadJob)
        .where(
            ModelDownloadJob.id == job_id,
            # 租户过滤只作用于 SELECT，批量 UPDATE 必须自己带上条件。
            ModelDownloadJob.tenant_id == current_tenant(),
        )
        .values(progress=max(0, min(100, percent)))
    )
    db.commit()


def _finish(db: Session, job_id: str, *, status_value: str, error: str = "", progress: int | None = None) -> None:
    """把任务落到终态（succeeded / failed）。"""
    values: dict[str, Any] = {
        "status": status_value,
        "error": error[:MAX_ERROR_LENGTH],
        "finished_at": now_utc(),
    }
    if progress is not None:
        values["progress"] = progress
    db.execute(
        update(ModelDownloadJob)
        .where(
            ModelDownloadJob.id == job_id,
            ModelDownloadJob.tenant_id == current_tenant(),
        )
        .values(**values)
    )
    db.commit()


async def _default_puller(model_name: str, on_progress: ProgressCallback) -> None:
    """默认的拉取实现：走 Ollama 的 `/api/pull`。"""
    await pull_model(model_name, on_progress=on_progress)


async def process_download_job(
    job_id: str,
    *,
    tenant_id: str,
    puller: Puller | None = None,
) -> dict[str, str]:
    """执行一个下载任务，返回 `{status, error?}`。"""
    token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            job = db.get(ModelDownloadJob, job_id)
            if job is None:
                return {"status": "missing"}

            kind = job.kind
            model_name = job.model_name

            # 原子地「认领」这个任务：只有把 status 从 pending 改成 running
            # 成功的那一方才继续往下做。两个 worker 同时看到 pending 时，
            # 只有一个能改成功——否则两边都会去拉同一个模型。
            claimed = db.execute(
                update(ModelDownloadJob)
                .where(
                    ModelDownloadJob.id == job_id,
                    ModelDownloadJob.status == JOB_PENDING,
                    ModelDownloadJob.tenant_id == current_tenant(),
                )
                .values(
                    status=JOB_RUNNING,
                    started_at=now_utc(),
                    heartbeat_at=now_utc(),
                    attempts=ModelDownloadJob.attempts + 1,
                )
            )
            db.commit()
            if affected_rows(claimed) == 0:
                return {"status": "skipped"}

            if kind not in (KIND_OLLAMA, KIND_ONNX):
                message = f"暂不支持的下载类型：{kind}"
                _finish(db, job_id, status_value=JOB_FAILED, error=message)
                return {"status": "failed", "error": message}

            throttle = ProgressThrottle()

            def on_progress(progress: PullProgress) -> None:
                if not throttle.should_write(progress.percent):
                    return
                _write_progress(db, job_id, progress.percent)

            try:
                if kind == KIND_ONNX:
                    await onnx_download.download_model(model_name, on_progress)
                else:
                    await (puller or _default_puller)(model_name, on_progress)
            except AppError as exc:
                logger.warning(
                    "模型下载任务失败",
                    extra={"fields": {"job_id": job_id, "model_name": model_name}},
                )
                message = exc.message[:MAX_ERROR_LENGTH]
                _finish(db, job_id, status_value=JOB_FAILED, error=message)
                return {"status": "failed", "error": message}
            except Exception as exc:
                logger.warning(
                    "模型下载任务失败",
                    extra={"fields": {"job_id": job_id, "model_name": model_name}},
                    exc_info=True,
                )
                message = str(exc)[:MAX_ERROR_LENGTH]
                _finish(db, job_id, status_value=JOB_FAILED, error=message)
                return {"status": "failed", "error": message}

            _finish(db, job_id, status_value=JOB_SUCCEEDED, progress=100)
            return {"status": "succeeded"}
    finally:
        reset_tenant(token)


async def drain_download_jobs(
    *,
    limit: int | None = None,
    puller: Puller | None = None,
) -> list[str]:
    """处理所有待办任务，返回本次处理的任务 id 列表。"""
    with SessionLocal() as db:
        rows = db.scalars(
            select(ModelDownloadJob)
            .where(ModelDownloadJob.status == JOB_PENDING)
            .order_by(ModelDownloadJob.created_at)
            .limit(limit if limit is not None else MAX_JOBS_PER_TICK)
            # worker 是进程级的：它要处理**所有租户**的任务。
            .execution_options(include_all_tenants=True)
        ).all()
        due = [(row.id, row.tenant_id) for row in rows]

    processed: list[str] = []
    for job_id, tenant_id in due:
        async with job_heartbeat(ModelDownloadJob, job_id):
            result = await process_download_job(job_id, tenant_id=tenant_id, puller=puller)
        processed.append(job_id)
        if result.get("status") == "failed":
            logger.info(
                "模型下载任务失败",
                extra={"fields": {"job_id": job_id, "error": result.get("error")}},
            )
    return processed


def _requeue_stale_running_jobs() -> None:
    """只恢复超时仍 running 的任务，避免多副本启动时抢走其他副本的在途下载。"""
    cutoff = now_utc() - timedelta(seconds=settings.model_download_stale_job_seconds)
    last_seen = func.coalesce(ModelDownloadJob.heartbeat_at, ModelDownloadJob.started_at)
    with SessionLocal() as db:
        db.execute(
            update(ModelDownloadJob)
            .where(
                ModelDownloadJob.status == JOB_RUNNING,
                last_seen.is_(None) | (last_seen < cutoff),
            )
            .values(status=JOB_PENDING, started_at=None, heartbeat_at=None)
        )
        db.commit()


async def model_download_worker_loop() -> None:
    """后台轮询。由 lifespan 启动，退出时取消。

    **开关没开就直接返回**：主会话只在 `MODEL_DOWNLOAD_WORKER_ENABLED=true`
    时才启动它，但这里也自己判一次——「进程起来时开关是关的」不该变成
    一个永远空转的后台任务。
    """
    if not enabled():
        logger.info("model download worker disabled")
        return

    logger.info(
        "model download worker started",
        extra={"fields": {"tick_seconds": settings.model_download_worker_tick_seconds}},
    )
    recovered = False
    while True:
        try:
            if not recovered:
                _requeue_stale_running_jobs()
                recovered = True
            await drain_download_jobs()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("model download tick failed")
        await asyncio.sleep(max(0.5, settings.model_download_worker_tick_seconds))
