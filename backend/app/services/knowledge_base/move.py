"""跨知识库移动文档与文件夹。

移动不是复制：文档、片段、关键词索引、向量桶与索引历史一起改挂到目标库，
源库的 ``chunk_count`` 同步扣减。跨库移动要求两库使用同一个嵌入实现——
否则向量空间不同，搬过去只会得到一条「检索时报 409」的文档。
"""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import (
    IndexJob,
    KnowledgeBase,
    KnowledgeChunk,
    KnowledgeChunkGroup,
    KnowledgeChunkTerm,
    KnowledgeChunkVectorBucket,
    KnowledgeDocument,
    KnowledgeFolder,
)
from app.services.knowledge_base import graph
from app.services.knowledge_base.folders import ensure_knowledge_folder, validate_folder_path
from app.services.knowledge_base.index_jobs import JOB_PENDING, JOB_RUNNING
from app.services.knowledge_base.knowledge import lock_knowledge_base

_BLOCKING_STATUSES = {JOB_PENDING, JOB_RUNNING}


def _lock_bases(db: Session, *base_ids: str) -> None:
    """按固定顺序锁库，避免两个相反方向的移动相互等待。"""
    for base_id in sorted(set(base_ids)):
        lock_knowledge_base(db, base_id)


def _load_base(db: Session, base_id: str, *, role: str) -> KnowledgeBase:
    base = db.get(KnowledgeBase, base_id)
    if base is None:
        raise AppError(ErrorCode.NOT_FOUND, f"{role}不存在", status_code=404)
    db.refresh(base)
    return base


def _ensure_movable(source: KnowledgeBase, target: KnowledgeBase) -> None:
    if target.is_system:
        raise AppError(ErrorCode.CONFLICT, "系统知识库不能作为移动目标", status_code=409)
    if source.id != target.id and source.is_system:
        raise AppError(ErrorCode.CONFLICT, "系统知识库里的文档不能移动到其他知识库", status_code=409)
    if source.id != target.id and source.embedding_model != target.embedding_model:
        raise AppError(
            ErrorCode.CONFLICT,
            "源知识库与目标知识库使用不同的嵌入模型，请先让两库模型一致或重建目标库索引后再移动",
            status_code=409,
        )


def _ensure_not_indexing(document: KnowledgeDocument) -> None:
    if document.index_status in _BLOCKING_STATUSES or document.update_status in _BLOCKING_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"文档「{document.name}」正在索引中，请等待索引完成后移动",
            status_code=409,
        )


def _move_document_rows(
    db: Session,
    document: KnowledgeDocument,
    *,
    source: KnowledgeBase,
    target: KnowledgeBase,
    folder_path: str,
) -> None:
    """把一篇文档的索引行挂到目标库；调用方负责锁库与前置校验。"""
    ensure_knowledge_folder(db, target.id, folder_path)
    chunk_count = document.chunk_count or 0
    if source.id != target.id:
        graph.delete_document_graph(db, source.id, [document.id])
        chunk_ids = select(KnowledgeChunk.id).where(KnowledgeChunk.document_id == document.id)
        db.execute(
            update(KnowledgeChunk)
            .where(KnowledgeChunk.document_id == document.id)
            .values(knowledge_base_id=target.id)
        )
        db.execute(
            update(KnowledgeChunkGroup)
            .where(KnowledgeChunkGroup.document_id == document.id)
            .values(knowledge_base_id=target.id)
        )
        db.execute(
            update(KnowledgeChunkTerm)
            .where(KnowledgeChunkTerm.chunk_id.in_(chunk_ids))
            .values(knowledge_base_id=target.id)
        )
        db.execute(
            update(KnowledgeChunkVectorBucket)
            .where(KnowledgeChunkVectorBucket.chunk_id.in_(chunk_ids))
            .values(knowledge_base_id=target.id)
        )
        db.execute(update(IndexJob).where(IndexJob.document_id == document.id).values(knowledge_base_id=target.id))
        source.chunk_count = max(0, (source.chunk_count or 0) - chunk_count)
        target.chunk_count = (target.chunk_count or 0) + chunk_count
    document.knowledge_base_id = target.id
    document.folder_path = folder_path


def move_document_to_base(
    db: Session,
    *,
    source_base_id: str,
    target_base_id: str,
    document_id: str,
    folder_path: str,
) -> KnowledgeDocument:
    """把一篇文档移动到目标库（同一库内移动等价于改目录）。"""
    target_folder = validate_folder_path(folder_path)
    _lock_bases(db, source_base_id, target_base_id)
    source = _load_base(db, source_base_id, role="源知识库")
    target = _load_base(db, target_base_id, role="目标知识库")
    _ensure_movable(source, target)

    document = db.get(KnowledgeDocument, document_id)
    if document is None or document.knowledge_base_id != source.id:
        raise AppError(ErrorCode.NOT_FOUND, "知识文档不存在", status_code=404)
    if source.id != target.id:
        _ensure_not_indexing(document)
    if document.folder_path == target_folder and source.id == target.id:
        return document

    _move_document_rows(
        db,
        document,
        source=source,
        target=target,
        folder_path=target_folder,
    )
    if source.id != target.id:
        graph.schedule_rebuild_if_present(db, target.id)
    db.flush()
    return document


def move_folder_to_base(
    db: Session,
    *,
    source_base_id: str,
    target_base_id: str,
    path: str,
    target_folder_path: str,
) -> dict[str, str | int]:
    """把源库的文件夹及其子目录整体移动，保持目录相对层级。"""
    source_path = validate_folder_path(path)
    target_parent = validate_folder_path(target_folder_path)
    if not source_path:
        raise AppError(ErrorCode.VALIDATION_ERROR, "不能移动根目录", status_code=422)

    _lock_bases(db, source_base_id, target_base_id)
    source = _load_base(db, source_base_id, role="源知识库")
    target = _load_base(db, target_base_id, role="目标知识库")
    _ensure_movable(source, target)

    folder_prefix = f"{source_path}/"
    documents = list(
        db.scalars(
            select(KnowledgeDocument).where(
                KnowledgeDocument.knowledge_base_id == source.id,
                KnowledgeDocument.folder_path.in_([source_path]),
            )
        ).all()
    )
    # 除直接位于该目录的文档外，子目录里的文档也要一起走。
    documents.extend(
        db.scalars(
            select(KnowledgeDocument).where(
                KnowledgeDocument.knowledge_base_id == source.id,
                KnowledgeDocument.folder_path.startswith(folder_prefix, autoescape=True),
            )
        ).all()
    )
    folders = list(
        db.scalars(
            select(KnowledgeFolder).where(
                KnowledgeFolder.knowledge_base_id == source.id,
                KnowledgeFolder.path.in_([source_path]),
            )
        ).all()
    )
    folders.extend(
        db.scalars(
            select(KnowledgeFolder).where(
                KnowledgeFolder.knowledge_base_id == source.id,
                KnowledgeFolder.path.startswith(folder_prefix, autoescape=True),
            )
        ).all()
    )
    if not documents and not folders:
        raise AppError(ErrorCode.NOT_FOUND, "知识库文件夹不存在", status_code=404)

    # 文档目录不一定会落成 knowledge_folders 行（纯文本导入只写 folder_path），
    # 所以把文档路径及祖先一起算进「要移动的目录」，否则空目录计数会少。
    folder_paths: set[str] = {folder.path for folder in folders}
    for document in documents:
        current = document.folder_path
        while current and current.startswith(source_path):
            folder_paths.add(current)
            if current == source_path:
                break
            current = current.rsplit("/", 1)[0] if "/" in current else ""
    folder_paths.add(source_path)

    folder_name = source_path.rsplit("/", 1)[-1]
    target_prefix = f"{target_parent}/{folder_name}" if target_parent else folder_name
    if source.id == target.id:
        if target_prefix == source_path:
            return {
                "source_base_id": source.id,
                "target_base_id": target.id,
                "source_path": source_path,
                "target_path": target_prefix,
                "moved_documents": 0,
                "moved_folders": 0,
            }
        if target_prefix.startswith(f"{source_path}/"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "不能把文件夹移动到它自己的子目录里", status_code=422)
    for document in documents:
        _ensure_not_indexing(document)

    ensure_knowledge_folder(db, target.id, target_parent)
    # 先记下源目录行，再移动；避免原地改名时删除与重建交叉。
    moved_folders = len(folder_paths)
    for document in documents:
        relative = document.folder_path[len(source_path) :]
        _move_document_rows(
            db,
            document,
            source=source,
            target=target,
            folder_path=target_prefix + relative,
        )
    for folder_path in sorted(folder_paths, key=lambda item: item.count("/")):
        relative = folder_path[len(source_path) :]
        ensure_knowledge_folder(db, target.id, target_prefix + relative)
    for folder in folders:
        db.delete(folder)
    if source.id != target.id:
        graph.schedule_rebuild_if_present(db, target.id)
    db.flush()
    return {
        "source_base_id": source.id,
        "target_base_id": target.id,
        "source_path": source_path,
        "target_path": target_prefix,
        "moved_documents": len(documents),
        "moved_folders": moved_folders,
    }
