"""外部知识库增量同步（推送式）。

外部系统用 base + source + external_id 定位一篇文档：
- 相同摘要重复推送直接返回 unchanged（幂等）；
- 内容变化时原地更新正文并重建片段/向量；
- 删除按 external_id 精确移除。

同步文档复用 `sync_source_key` / `sync_relative_path` 两列定位，和本地目录同步
共用同一套字段；`sync_source_key` 是外部来源名的 SHA-256，不存明文来源名。
"""

from __future__ import annotations

from hashlib import sha256
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.services.governance import sensitivity
from app.services.knowledge_base.index_jobs import (
    DOC_PENDING,
    DOC_READY,
    JOB_PENDING,
    JOB_RUNNING,
    latest_job_for_document,
)
from app.services.knowledge_base.knowledge import (
    delete_document,
    lock_knowledge_base,
    replace_document_chunks,
)


def source_key(external_source: str) -> str:
    return sha256(external_source.strip().encode("utf-8")).hexdigest()


def _validate_external_id(external_id: str) -> str:
    value = external_id.strip()
    if not value or len(value) > 200 or any(ord(char) < 32 for char in value) or "/" in value:
        raise AppError(ErrorCode.VALIDATION_ERROR, "外部文档 ID 不合法", status_code=422)
    return value


def _busy(document: KnowledgeDocument, db: Session) -> bool:
    latest = latest_job_for_document(db, document.id)
    return (
        document.update_status == "pending"
        or document.index_status == DOC_PENDING
        or (latest is not None and latest.status in {JOB_PENDING, JOB_RUNNING})
    )


def upsert_external_document(
    db: Session,
    base: KnowledgeBase,
    *,
    external_source: str,
    external_id: str,
    name: str,
    content: str,
    folder_path: str = "",
    category: str = "",
    source: str = "",
    tags: list[str] | None = None,
    sensitivity_level: str | None = None,
) -> tuple[KnowledgeDocument, Literal["created", "updated", "unchanged"]]:
    if not external_source.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "外部来源不能为空", status_code=422)
    external_id = _validate_external_id(external_id)
    if not content.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "文档正文不能为空", status_code=422)

    lock_knowledge_base(db, base.id)
    key = source_key(external_source)
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.knowledge_base_id == base.id,
            KnowledgeDocument.sync_source_key == key,
            KnowledgeDocument.sync_relative_path == external_id,
        )
    )
    digest = sha256(content.encode("utf-8")).hexdigest()
    if document is not None:
        if document.sync_digest == digest and document.index_status == DOC_READY:
            return document, "unchanged"
        if _busy(document, db):
            raise AppError(ErrorCode.CONFLICT, "同步文档正在索引，请稍后重试", status_code=409)
        document.name = name
        document.folder_path = folder_path
        document.category = category
        document.source = source
        document.tags = list(dict.fromkeys(tags or []))
        document.content = content
        document.sync_digest = digest
        document.update_status = ""
        document.update_error = ""
        document.index_status = DOC_READY
        document.index_error = ""
        replace_document_chunks(db, document, content)
        return document, "updated"

    level = sensitivity.normalize_or(sensitivity_level, base.sensitivity)
    document = KnowledgeDocument(
        knowledge_base_id=base.id,
        name=name,
        folder_path=folder_path,
        category=category,
        source=source,
        tags=list(dict.fromkeys(tags or [])),
        content=content,
        editable_text=False,
        sync_source_key=key,
        sync_relative_path=external_id,
        sync_digest=digest,
        index_status=DOC_PENDING,
        sensitivity=level,
        sensitivity_source="manual" if sensitivity_level else "inherited",
    )
    db.add(document)
    db.flush()
    replace_document_chunks(db, document, content)
    document.index_status = DOC_READY
    return document, "created"


def delete_external_document(
    db: Session,
    base: KnowledgeBase,
    *,
    external_source: str,
    external_id: str,
) -> KnowledgeDocument:
    external_id = _validate_external_id(external_id)
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.knowledge_base_id == base.id,
            KnowledgeDocument.sync_source_key == source_key(external_source),
            KnowledgeDocument.sync_relative_path == external_id,
        )
    )
    if document is None:
        raise AppError(ErrorCode.NOT_FOUND, "External document not found", status_code=404)
    if _busy(document, db):
        raise AppError(ErrorCode.CONFLICT, "同步文档正在索引，请稍后重试", status_code=409)
    delete_document(db, document)
    return document


def list_external_documents(
    db: Session, base: KnowledgeBase, *, external_source: str, limit: int, offset: int
) -> tuple[list[KnowledgeDocument], int]:
    conditions = (
        KnowledgeDocument.knowledge_base_id == base.id,
        KnowledgeDocument.sync_source_key == source_key(external_source),
        KnowledgeDocument.sync_relative_path.is_not(None),
    )
    total = db.scalar(select(func.count()).select_from(KnowledgeDocument).where(*conditions)) or 0
    items = db.scalars(
        select(KnowledgeDocument)
        .where(*conditions)
        .order_by(KnowledgeDocument.sync_relative_path, KnowledgeDocument.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(items), total
