"""索引 worker：后台把排队中的文档变成可检索的内容。

一个任务的生命周期：

```
pending ──► running ──► succeeded   文档 index_status = ready
                │
                └──► failed        文档 index_status = failed，错误写进 index_error
```

三条设计取舍：

1. **失败时保留暂存原件。** 用户装了 OCR 引擎之后要能重试同一份文件，
   原件丢了就只能重新上传。成功后立刻删掉——库里只留文本。
2. **重试是原地重排，不是新建任务。** `attempts` 累加而不是清零——
   连着失败三次的任务和第一次就失败的任务，性质不同。
3. **任务用原子 UPDATE 认领。** 把 status 从 pending 改成 running 的那一步
   只有一个 worker 能成功——否则两边都会写一遍块，
   而 `knowledge_base.chunk_count` 会被加成两倍。
4. **每个数据库只运行一个索引 worker。** 启动时将上次进程中断的任务重新排队。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import func, select, update

from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.models.entities import IndexJob, KnowledgeDocument, now_utc
from app.services.knowledge_base import graph
from app.services.knowledge_base.index_jobs import (
    DOC_FAILED,
    DOC_READY,
    JOB_FAILED,
    JOB_PENDING,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    cleanup_orphan_sources,
    discard_source,
    index_input_source,
    resolve_source,
)
from app.services.knowledge_base.knowledge import replace_document_chunks
from app.services.knowledge_base.ocr import OcrFailed, get_ocr_provider
from app.services.knowledge_base.parsing import NeedsOcrError, extract_pdf_pages, extract_text
from app.services.operations.job_heartbeat import job_heartbeat

logger = logging.getLogger(__name__)

_MAX_ERROR_LENGTH = 500


def _extract_job_text(source_path: str | None, filename: str, content: str) -> str | dict[int, str]:
    """把原件变成纯文本。文本层抽不出来就交给 OCR。

    这个函数是**同步且阻塞**的（解析库、OCR 引擎都是同步 API），
    所以调用方必须把它丢进线程里跑——否则一份 30 页的扫描件会把
    整个事件循环卡住几十秒，连带所有 HTTP 请求和 SSE 都停摆。
    """
    if not source_path:
        # 没有原件的任务：内容本来就在文档里（纯文本导入的兜底分支）。
        return content

    path = resolve_source(source_path)
    if not path.exists():
        raise FileNotFoundError("暂存的原始文件已不存在，请重新上传该文档")
    data = path.read_bytes()

    is_pdf = path.suffix.lower() == ".pdf"
    try:
        if is_pdf:
            return extract_pdf_pages(data)
        return extract_text(filename, data)
    except NeedsOcrError as exc:
        # 没有文本层——可能是扫描版 PDF，也可能就是一张图片。
        # `exc.pages` 只列出**缺文本层的那几页**：混合型 PDF 里已经有
        # 文本的页不在里面，OCR 完再按页序拼回去。
        provider = get_ocr_provider()
        rendered = provider.ocr(filename, data, pages=exc.pages)
        merged = dict(exc.page_texts)
        merged.update({index: text for index, text in rendered.items() if text.strip()})
        if not merged:
            raise OcrFailed("OCR 没有识别出任何文字") from exc
        if is_pdf:
            return merged
        return "\n\n".join(merged[index] for index in sorted(merged))


async def process_index_job(job_id: str, *, tenant_id: str) -> dict[str, str | int]:
    """执行一个索引任务，返回 {status, error?}。"""
    token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            job = db.get(IndexJob, job_id)
            if job is None:
                return {"status": "missing"}

            document_id = job.document_id
            source_path = job.source_path
            filename = job.filename

            # 原子地「认领」这个任务：只有把 status 从 pending 改成 running
            # 成功的那一方才继续往下做。两个 worker 同时看到 pending 时，
            # 只有一个能改成功——否则两边都会去写一遍块，
            # 而 knowledge_base.chunk_count 会被加成两倍。
            claimed = db.execute(
                update(IndexJob)
                .where(IndexJob.id == job_id, IndexJob.status == JOB_PENDING)
                .values(
                    status=JOB_RUNNING,
                    started_at=now_utc(),
                    heartbeat_at=now_utc(),
                    attempts=IndexJob.attempts + 1,
                    input_source=index_input_source(source_path, job.pending_text),
                )
            )
            db.commit()
            if affected_rows(claimed) == 0:
                return {"status": "skipped"}

            document = db.get(KnowledgeDocument, document_id)
            if document is None:
                # 文档被删了（SQLite 不强制外键，级联靠显式清理）。
                job.status = JOB_FAILED
                job.error = "文档已被删除"
                job.finished_at = now_utc()
                db.commit()
                discard_source(source_path)
                return {"status": "failed", "error": "文档已被删除"}

            try:
                # 解析与 OCR 都是阻塞调用——放到线程里跑，事件循环不能被占住。
                # 超时是必要的护栏：OCR 卡在一张病态图片上时，
                # 没有超时整个队列会永久停在这一页。
                extracted = await asyncio.wait_for(
                    asyncio.to_thread(
                        _extract_job_text,
                        source_path,
                        filename,
                        document.content if job.pending_text is None else job.pending_text,
                    ),
                    timeout=settings.knowledge_index_extract_timeout_seconds,
                )
                if isinstance(extracted, dict):
                    pages = sorted(extracted.items())
                    text = "\n\n".join(page_text for _, page_text in pages)
                    chunk_count = replace_document_chunks(db, document, text, pages=pages)
                else:
                    text = extracted
                    chunk_count = replace_document_chunks(db, document, text)
                document.content = text
                if source_path:
                    document.editable_text = False
                document.index_status = DOC_READY
                document.index_error = ""
                document.update_status = ""
                document.update_error = ""
                job.status = JOB_SUCCEEDED
                job.error = ""
                job.pending_text = None
                job.chunk_count = chunk_count
                job.finished_at = now_utc()
                retain_source = bool(source_path and settings.knowledge_retain_originals)
                if source_path:
                    db.execute(
                        update(IndexJob)
                        .where(
                            IndexJob.document_id == document_id,
                            IndexJob.id != job_id,
                            IndexJob.status == JOB_SUCCEEDED,
                        )
                        .values(source_path="")
                    )
                if not retain_source:
                    job.source_path = ""
                db.commit()
                if graph.schedule_rebuild_if_present(db, document.knowledge_base_id):
                    db.commit()
            except TimeoutError:
                db.rollback()
                limit = settings.knowledge_index_extract_timeout_seconds
                logger.warning(
                    "索引任务超时",
                    extra={"fields": {"job_id": job_id, "filename": filename}},
                )
                _mark_failed(
                    job_id,
                    document_id,
                    TimeoutError(f"解析超时（超过 {limit:.0f} 秒）"),
                )
                return {"status": "failed", "error": f"解析超时（超过 {limit:.0f} 秒）"}
            except Exception as exc:
                db.rollback()
                logger.warning(
                    "索引任务失败",
                    extra={"fields": {"job_id": job_id, "filename": filename}},
                    exc_info=True,
                )
                _mark_failed(job_id, document_id, exc)
                # **原件留着**：用户可能装了 OCR 引擎后重试同一份文件。
                return {"status": "failed", "error": str(exc)[:_MAX_ERROR_LENGTH]}

        # 成功了才删原件——失败时留着，好让重试能接着用。
        if not retain_source:
            discard_source(source_path)
        return {"status": "succeeded", "chunks": chunk_count}
    finally:
        reset_tenant(token)


def _mark_failed(job_id: str, document_id: str, exc: Exception) -> None:
    """用**另一个会话**回写失败状态。

    失败时当前会话已经回滚，状态不能跟着丢——这和 cron 调度的处理一样。
    """
    message = str(exc)[:_MAX_ERROR_LENGTH]
    with SessionLocal() as db:
        job = db.get(IndexJob, job_id)
        if job is not None:
            job.status = JOB_FAILED
            job.error = message
            job.finished_at = now_utc()
        document = db.get(KnowledgeDocument, document_id)
        if document is not None:
            if document.index_status == DOC_READY:
                document.update_status = JOB_FAILED
                document.update_error = message
            else:
                document.index_status = DOC_FAILED
                document.index_error = message
        db.commit()


async def drain_index_jobs(*, limit: int | None = None) -> list[str]:
    """处理所有待办任务，返回本次处理的任务 id 列表。"""
    with SessionLocal() as db:
        rows = db.scalars(
            select(IndexJob)
            .where(IndexJob.status == JOB_PENDING)
            .order_by(IndexJob.created_at)
            .limit(limit if limit is not None else settings.knowledge_index_max_jobs_per_tick)
            .execution_options(include_all_tenants=True)
        ).all()
        due = [(row.id, row.tenant_id) for row in rows]

    processed: list[str] = []
    for job_id, tenant_id in due:
        async with job_heartbeat(IndexJob, job_id):
            result = await process_index_job(job_id, tenant_id=tenant_id)
        processed.append(job_id)
        if result.get("status") == "failed":
            logger.info(
                "索引任务失败",
                extra={"fields": {"job_id": job_id, "error": result.get("error")}},
            )
    return processed


def _requeue_stale_running_jobs() -> None:
    """只恢复超时仍 running 的任务，避免多副本启动时抢走其他副本的在途任务。"""
    cutoff = now_utc() - timedelta(seconds=settings.knowledge_index_stale_job_seconds)
    last_seen = func.coalesce(IndexJob.heartbeat_at, IndexJob.started_at)
    with SessionLocal() as db:
        db.execute(
            update(IndexJob)
            .where(
                IndexJob.status == JOB_RUNNING,
                last_seen.is_(None) | (last_seen < cutoff),
            )
            .values(status=JOB_PENDING, started_at=None, heartbeat_at=None)
        )
        db.commit()


async def index_worker_loop() -> None:
    """后台轮询。由 lifespan 启动，退出时取消。"""
    logger.info(
        "knowledge index worker started",
        extra={"fields": {"tick_seconds": settings.knowledge_index_tick_seconds}},
    )
    recovered = False
    while True:
        try:
            if not recovered:
                _requeue_stale_running_jobs()
                recovered = True
            await drain_index_jobs()
            with SessionLocal() as db:
                cleanup_orphan_sources(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("knowledge index tick failed")
        await asyncio.sleep(max(0.5, settings.knowledge_index_tick_seconds))
