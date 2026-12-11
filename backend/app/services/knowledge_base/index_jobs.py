"""知识库索引任务：排队、状态、失败重试。

**为什么要有队列。** 文件上传要做的事里，只有一件是慢的：把文件变成文本
（PDF 解析、Office 解压、OCR）。这件事可能失败（文件损坏、扫描件没装 OCR），
而且可能慢到让 HTTP 请求超时。所以「文档已入库」和「文档可检索」必须拆成
两件事：

- 上传接口只做**确定且快**的事：校验大小、校验扩展名、暂存原件、建文档、
  排队，然后立刻返回 201；
- 慢活交给后台 worker，失败写进 `index_status` / `index_error`，用户看得见、
  点一下就能重试。

**原件放哪。** 库里只留文本，原件放在暂存目录，处理完即删。但「处理完」
之前它必须还在——OCR 要读的就是这个原件。暂存目录默认在 artifact 目录下，
进程重启后残留的原件会被下一次轮询清掉（见 `cleanup_orphan_sources`）。

**谁在跑。** 进程内轮询（和 cron 调度一个模式）：单实例够用，多实例会重复
处理——这一点在文档里明说，不假装支持。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.result import affected_rows
from app.models.entities import IndexJob, KnowledgeDocument, now_utc
from app.services.knowledge_base import originals

logger = logging.getLogger(__name__)

# 任务状态
JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_FAILED = "failed"

# 文档索引状态
DOC_PENDING = "pending"
DOC_READY = "ready"
DOC_FAILED = "failed"

# 暂存目录里允许保留多久（秒）。超过这个时间还没被处理的，视为上次进程
# 崩溃留下的残骸，直接清掉——原件没有价值了，任务本身在库里。
ORPHAN_SOURCE_TTL_SECONDS = 24 * 3600


def staging_root() -> Path:
    """暂存目录。默认挂在 artifact 目录下，跟着配置走。

    **刻意留在本地，不走存储后端。** 这里放的是「上传原件的临时副本」：
    处理完即删，还有 24 小时孤儿清理——它的生命周期只有一次索引任务那么长。
    放到远端存储没有收益（对象存储的删除也不是即时的），却会让暂存区的
    清理依赖远端配额与可见性。真正要长期留存的东西（产物、技能资源）才走
    `app/services/storage/` 里的协议。
    """
    configured = (settings.knowledge_index_staging_dir or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(settings.artifact_dir).expanduser().resolve() / "knowledge-index"


def _safe_stored_name(source_path: str) -> str:
    """校验暂存文件名。

    暂存文件名是我们自己生成的（uuid + 扩展名），但它会从数据库回到磁盘路径上，
    所以必须当成**不可信输入**处理：只接受单层文件名，不接受任何分隔符。
    """
    if not source_path:
        raise ValueError("空的暂存文件名")
    if "/" in source_path or "\\" in source_path:
        raise ValueError(f"暂存文件名不允许包含路径分隔符：{source_path}")
    if source_path in {".", ".."} or ".." in source_path:
        raise ValueError(f"非法的暂存文件名：{source_path}")
    if Path(source_path).name != source_path:
        raise ValueError(f"非法的暂存文件名：{source_path}")
    return source_path


def safe_display_filename(filename: str) -> str:
    """把上传文件名收拾成能安全入库的名字。

    浏览器可能送完整路径（`C:\\fakepath\\a.txt`），也可能送超长名字。
    这里只保留最后一段并截断——名字是给人看的，不是用来定位文件的
    （文件定位靠 `source_path`）。
    """
    normalized = (filename or "").replace("\\", "/")
    base = normalized.rsplit("/", 1)[-1].strip()
    if not base:
        return "upload.txt"
    return base[:200]


def stage_source(filename: str, data: bytes) -> str:
    """把原件写进暂存目录，返回存储用的文件名。

    只保留扩展名——原始文件名可能带路径、可能很长、可能含非 ASCII，
    这些都不该落进磁盘路径。文档名另行存在 `knowledge_documents.name`。
    """
    suffix = Path(filename).suffix.lower()
    # 只保留字母数字和点，长度封顶，避免构造出奇怪的路径
    safe_suffix = "".join(ch for ch in suffix if ch.isalnum() or ch == ".")[:16]
    stored = f"{uuid4().hex}{safe_suffix}"
    root = staging_root()
    root.mkdir(parents=True, exist_ok=True)
    target = root / stored
    target.write_bytes(data)
    return stored


def resolve_source(source_path: str) -> Path:
    """暂存文件名 → 绝对路径。越界一律拒绝。"""
    stored = _safe_stored_name(source_path)
    root = staging_root()
    target = (root / stored).resolve()
    # 双保险：即便名字校验被绕过，也不能落到暂存目录之外
    if root not in target.parents and target != root:
        raise ValueError(f"暂存路径越界：{source_path}")
    return target


def discard_source(source_path: str) -> None:
    """删掉暂存原件。删不掉不算失败——它只是占点空间。"""
    if not source_path:
        return
    try:
        target = resolve_source(source_path)
    except ValueError:
        return
    try:
        target.unlink(missing_ok=True)
    except OSError:
        logger.warning(
            "删除暂存原件失败",
            extra={"fields": {"source_path": source_path}},
            exc_info=True,
        )


def cleanup_orphan_sources(db: Session) -> int:
    """清掉「任务已经不在库里」的暂存原件，返回清理数量。

    典型场景：进程在任务排队期间被杀掉，原件留在磁盘上而任务从没执行。
    这类文件没有任何价值（库里没有对应任务），留着只是占空间。

    **只删没人引用的**：还在队列里等重试的任务，它的原件必须留着——
    用户可能装了 OCR 引擎后要把同一份文件再跑一遍。

    注意这里要跨租户看：某个租户的任务挂了，不能让另一个租户的清理
    把它的原件删掉。
    """
    referenced = set(
        db.scalars(
            select(IndexJob.source_path)
            .where(IndexJob.source_path != "")
            .execution_options(include_all_tenants=True)
        ).all()
    )
    root = staging_root()
    if not root.exists():
        return 0
    removed = 0
    now_ts = now_utc().timestamp()
    for path in root.iterdir():
        if not path.is_file():
            continue
        if path.name in referenced:
            continue
        try:
            age = now_ts - path.stat().st_mtime
        except OSError:
            continue
        if age < ORPHAN_SOURCE_TTL_SECONDS:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def index_input_source(
    source_path: str | None, pending_text: str | None
) -> Literal["original_file", "existing_text", "submitted_text"]:
    if source_path:
        return "original_file"
    return "submitted_text" if pending_text is not None else "existing_text"


def enqueue_index_job(
    db: Session,
    *,
    document: KnowledgeDocument,
    filename: str,
    source_path: str = "",
    pending_text: str | None = None,
) -> IndexJob:
    """给文档排一个索引任务。"""
    job = IndexJob(
        knowledge_base_id=document.knowledge_base_id,
        document_id=document.id,
        filename=filename,
        status=JOB_PENDING,
        source_path=source_path,
        pending_text=pending_text,
        input_source=index_input_source(source_path, pending_text),
    )
    db.add(job)
    db.flush()
    return job


def list_jobs(db: Session, knowledge_base_id: str, *, limit: int, offset: int) -> tuple[list[IndexJob], int]:
    """列出知识库下的索引任务，新的在前。"""
    scope = IndexJob.knowledge_base_id == knowledge_base_id
    total = db.scalar(select(func.count(IndexJob.id)).where(scope)) or 0
    items = list(
        db.scalars(
            select(IndexJob)
            .where(scope)
            .order_by(IndexJob.created_at.desc(), IndexJob.id)
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return items, total


def latest_job_for_document(db: Session, document_id: str) -> IndexJob | None:
    """文档最近一次索引任务。"""
    return db.scalars(
        select(IndexJob)
        .where(IndexJob.document_id == document_id)
        .order_by(IndexJob.created_at.desc(), IndexJob.id)
        .limit(1)
    ).first()


def retry_job(db: Session, job: IndexJob) -> IndexJob:
    """把失败的任务重新排队。

    重新排队而不是原地重置 attempts——**重试次数要留着**：
    连着失败三次的任务和第一次就失败的任务，性质不同。
    """
    result = db.execute(
        update(IndexJob)
        .where(
            IndexJob.id == job.id,
            IndexJob.status == JOB_FAILED,
        )
        .values(
            status=JOB_PENDING,
            error="",
            finished_at=None,
            input_source=index_input_source(job.source_path, job.pending_text),
        )
    )
    if affected_rows(result) != 1:
        raise busy_document()
    db.flush()
    return job


def busy_document() -> AppError:
    return AppError(ErrorCode.CONFLICT, "此文档已有索引任务正在处理", status_code=409)


def begin_document_update(db: Session, document: KnowledgeDocument) -> None:
    """Reserve the update slot while leaving the published index available."""
    result = db.execute(
        update(KnowledgeDocument)
        .where(
            KnowledgeDocument.id == document.id,
            KnowledgeDocument.index_status == DOC_READY,
            KnowledgeDocument.update_status != JOB_PENDING,
        )
        .values(update_status=JOB_PENDING, update_error="")
    )
    if affected_rows(result) != 1:
        raise busy_document()


def requeue_document(db: Session, document: KnowledgeDocument) -> IndexJob:
    """给文档排一次新的索引任务（用户点「重新索引」）。

    三种情况分别处理：

    - 上次**失败**了 → 把那个任务重新排队。原件还在（失败时我们留着它），
      所以重试能用同一份文件——这正是「用户装了 OCR 引擎再试一次」的场景。
    - 上次**成功**了 → 排一个新任务。原件已经删了，worker 会直接用文档里
      现有的文本重新切块。
    - 从来没有任务（纯文本导入）→ 同样排一个新任务，重新切块。
    """
    if document.index_status == DOC_READY:
        begin_document_update(db, document)
    job = latest_job_for_document(db, document.id)
    if job is not None and job.status in {JOB_PENDING, JOB_RUNNING}:
        raise busy_document()
    if job is not None and job.status == JOB_FAILED:
        if document.index_status != DOC_READY:
            document.index_status = DOC_PENDING
            document.index_error = ""
        return retry_job(db, job)

    source_path = job.source_path if job is not None else ""
    if source_path:
        try:
            if not resolve_source(source_path).exists():
                source_path = ""
        except ValueError:
            source_path = ""
    filename = job.filename if job is not None and source_path else document.name
    if not source_path and document.original_key:
        # 长期保留的原件是这里唯一还能拿到的输入：暂存区那份早已随索引成功清理。
        # 没有它就只剩「按现有文本重新切块」，换了解析器/OCR 也验证不了。
        try:
            data = originals.read(document)
        except Exception as exc:  # noqa: BLE001 - 存储不可用时退回「按文本重切」
            logger.warning(
                "Original document unavailable for reindex; using existing text",
                extra={"fields": {"document_id": document.id, "error_type": type(exc).__name__}},
            )
            data = None
        if data is not None:
            source_path = stage_source(document.original_name or document.name, data)
            filename = document.original_name or document.name
    return enqueue_index_job(
        db,
        document=document,
        filename=filename,
        source_path=source_path,
    )
