"""知识图谱构建后台 worker。

与知识索引队列同一个模式：任务持久化、进程内轮询、启动时把上次中断的
``running`` 任务改回 ``pending``。构建是显式动作，不会自动在每次检索时触发。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.models.entities import now_utc
from app.models.knowledge import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeGraphDocument,
    KnowledgeGraphEntity,
    KnowledgeGraphJob,
    KnowledgeGraphRelation,
)
from app.services.knowledge_base import graph, graph_aliases, graph_cache, graph_extract, graph_reports
from app.services.knowledge_base.graph_extract import ChunkGraph
from app.services.model_providers.local_catalog import effective_default_model

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 500
GraphExtractor = Callable[..., Awaitable[ChunkGraph]]


def _model_name() -> str:
    return (settings.knowledge_graph_model or effective_default_model()).strip()


def _graph_document(db: Session, base_id: str, document_id: str) -> KnowledgeGraphDocument:
    row = db.scalars(
        select(KnowledgeGraphDocument).where(
            KnowledgeGraphDocument.knowledge_base_id == base_id,
            KnowledgeGraphDocument.document_id == document_id,
        )
    ).first()
    if row is None:
        row = KnowledgeGraphDocument(
            knowledge_base_id=base_id,
            document_id=document_id,
            status=graph.DOC_PENDING,
        )
        db.add(row)
        db.flush()
    return row


def _reset_document_rows(db: Session, document_id: str) -> None:
    db.execute(delete(KnowledgeGraphEntity).where(KnowledgeGraphEntity.document_id == document_id))
    db.execute(delete(KnowledgeGraphRelation).where(KnowledgeGraphRelation.document_id == document_id))


async def process_graph_job(
    job_id: str,
    *,
    tenant_id: str,
    extractor: GraphExtractor | None = None,
) -> dict[str, str]:
    token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            job = db.get(KnowledgeGraphJob, job_id)
            if job is None:
                return {"status": "missing"}
            claimed = db.execute(
                update(KnowledgeGraphJob)
                .where(
                    KnowledgeGraphJob.id == job_id,
                    KnowledgeGraphJob.status == graph.JOB_PENDING,
                )
                .values(status=graph.JOB_RUNNING, started_at=now_utc())
            )
            db.commit()
            if affected_rows(claimed) == 0:
                return {"status": "skipped"}

            job = db.get(KnowledgeGraphJob, job_id)
            assert job is not None
            if job.kind == "communities":
                return await graph_reports.process_community_job(db, job)
            base_id = job.knowledge_base_id
            documents = list(
                db.scalars(
                    select(KnowledgeDocument)
                    .where(
                        KnowledgeDocument.knowledge_base_id == base_id,
                        KnowledgeDocument.index_status == "ready",
                    )
                    .order_by(KnowledgeDocument.id)
                ).all()
            )
            job.total_documents = len(documents)
            job.total_chunks = sum(int(document.chunk_count or 0) for document in documents)
            db.commit()

            document_ids = {document.id for document in documents}
            for stale in db.scalars(
                select(KnowledgeGraphDocument).where(KnowledgeGraphDocument.knowledge_base_id == base_id)
            ).all():
                if stale.document_id not in document_ids:
                    db.delete(stale)
            db.commit()

            model = _model_name()
            aliases = graph_aliases.resolve_map(db, base_id)
            extract = extractor or graph_extract.extract_chunk
            failed_documents = 0
            last_failure = ""
            for document in documents:
                chunks = list(
                    db.scalars(
                        select(KnowledgeChunk)
                        .where(
                            KnowledgeChunk.knowledge_base_id == base_id,
                            KnowledgeChunk.document_id == document.id,
                        )
                        .order_by(KnowledgeChunk.seq, KnowledgeChunk.id)
                    ).all()
                )
                state = _graph_document(db, base_id, document.id)
                state.status = graph.DOC_PROCESSING
                state.error = ""
                _reset_document_rows(db, document.id)
                db.commit()

                extracted = 0
                errors: list[str] = []
                for chunk in chunks:
                    digest = graph_cache.chunk_digest(chunk.text)
                    result = graph_cache.get(db, base_id=base_id, model=model, digest=digest)
                    if result is not None:
                        result = replace(result, ordinal=chunk.seq)
                    else:
                        try:
                            result = await extract(
                                db,
                                model=model,
                                filename=document.name,
                                ordinal=chunk.seq,
                                text=chunk.text,
                            )
                        except Exception as exc:  # noqa: BLE001 - 单片段失败不拖垮整份文档
                            if isinstance(exc, AppError) and exc.code == ErrorCode.MODEL_NOT_CONFIGURED:
                                state.status = graph.DOC_FAILED
                                state.error = str(exc)[:MAX_ERROR_LENGTH]
                                db.commit()
                                raise
                            logger.warning(
                                "knowledge graph extraction failed",
                                extra={
                                    "fields": {
                                        "document_id": document.id,
                                        "chunk_id": chunk.id,
                                        "error_type": type(exc).__name__,
                                    }
                                },
                            )
                            errors.append(str(exc)[:200])
                            result = None
                        else:
                            graph_cache.put(
                                db,
                                base_id=base_id,
                                model=model,
                                digest=digest,
                                result=result,
                            )
                    if result is not None:
                        extracted += 1
                        seen_entities: set[str] = set()
                        inserted_entities = 0
                        for entity in result.entities:
                            key, display_name = graph_aliases.resolve_entity(entity.name, aliases)
                            if not key or key in seen_entities:
                                continue
                            seen_entities.add(key)
                            inserted_entities += 1
                            db.add(
                                KnowledgeGraphEntity(
                                    knowledge_base_id=base_id,
                                    document_id=document.id,
                                    chunk_id=chunk.id,
                                    ordinal=chunk.seq,
                                    name_key=key,
                                    name=display_name,
                                    type=entity.type or "other",
                                    description=entity.description,
                                )
                            )
                        seen_relations: set[tuple[str, str, str]] = set()
                        inserted_relations = 0
                        for relation in result.relations:
                            source, _ = graph_aliases.resolve_entity(relation.source, aliases)
                            target, _ = graph_aliases.resolve_entity(relation.target, aliases)
                            if not source or not target or source == target or not relation.label:
                                continue
                            relation_key = (source, target, relation.label)
                            if relation_key in seen_relations:
                                continue
                            seen_relations.add(relation_key)
                            inserted_relations += 1
                            db.add(
                                KnowledgeGraphRelation(
                                    knowledge_base_id=base_id,
                                    document_id=document.id,
                                    chunk_id=chunk.id,
                                    ordinal=chunk.seq,
                                    source_key=source,
                                    target_key=target,
                                    label=relation.label,
                                    description=relation.description,
                                    strength=relation.strength,
                                )
                            )
                        job.entity_count += inserted_entities
                        job.relation_count += inserted_relations
                    job.processed_chunks += 1
                    db.commit()

                if chunks and extracted == 0:
                    state.status = graph.DOC_FAILED
                    state.error = (errors[-1] if errors else "图谱抽取失败")[:MAX_ERROR_LENGTH]
                    failed_documents += 1
                    last_failure = state.error
                else:
                    state.status = graph.DOC_READY
                    state.error = (
                        f"{len(chunks) - extracted} of {len(chunks)} passages could not be extracted"
                        if extracted != len(chunks)
                        else ""
                    )[:MAX_ERROR_LENGTH]
                job.processed_documents += 1
                db.commit()

            job = db.get(KnowledgeGraphJob, job_id)
            assert job is not None
            all_failed = bool(documents) and failed_documents == len(documents)
            job.status = graph.JOB_FAILED if all_failed else graph.JOB_SUCCEEDED
            job.finished_at = now_utc()
            if failed_documents:
                job.error = f"{failed_documents} of {len(documents)} documents failed"
                if all_failed and last_failure:
                    job.error = f"{job.error}: {last_failure}"
                job.error = job.error[:MAX_ERROR_LENGTH]
            db.commit()
            if all_failed:
                return {"status": "failed", "error": job.error}
            return {"status": "succeeded"}
    except Exception as exc:  # noqa: BLE001 - worker 结束后把失败写回任务
        logger.warning("knowledge graph job failed", exc_info=True)
        with SessionLocal() as db:
            job = db.get(KnowledgeGraphJob, job_id)
            if job is not None:
                job.status = graph.JOB_FAILED
                job.error = str(exc)[:MAX_ERROR_LENGTH]
                job.finished_at = now_utc()
                db.commit()
        return {"status": "failed", "error": str(exc)[:MAX_ERROR_LENGTH]}
    finally:
        reset_tenant(token)


async def drain_graph_jobs(*, limit: int | None = None, extractor: GraphExtractor | None = None) -> list[str]:
    with SessionLocal() as db:
        rows = db.scalars(
            select(KnowledgeGraphJob)
            .where(KnowledgeGraphJob.status == graph.JOB_PENDING)
            .order_by(KnowledgeGraphJob.created_at)
            .limit(limit if limit is not None else 3)
            .execution_options(include_all_tenants=True)
        ).all()
        due = [(row.id, row.tenant_id) for row in rows]
    processed: list[str] = []
    for job_id, tenant_id in due:
        result = await process_graph_job(job_id, tenant_id=tenant_id, extractor=extractor)
        processed.append(job_id)
        if result.get("status") == "failed":
            logger.info(
                "knowledge graph job failed",
                extra={"fields": {"job_id": job_id, "error": result.get("error")}},
            )
    return processed


def _requeue_stale_running_jobs() -> None:
    with SessionLocal() as db:
        db.execute(
            update(KnowledgeGraphJob)
            .where(KnowledgeGraphJob.status == graph.JOB_RUNNING)
            .values(status=graph.JOB_PENDING, started_at=None)
        )
        db.commit()


async def graph_worker_loop() -> None:
    if not settings.knowledge_graph_enabled:
        logger.info("knowledge graph worker disabled")
        return
    logger.info(
        "knowledge graph worker started",
        extra={"fields": {"tick_seconds": settings.knowledge_graph_tick_seconds}},
    )
    recovered = False
    while True:
        try:
            if not recovered:
                _requeue_stale_running_jobs()
                recovered = True
            await drain_graph_jobs()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("knowledge graph tick failed")
        await asyncio.sleep(max(0.5, settings.knowledge_graph_tick_seconds))
