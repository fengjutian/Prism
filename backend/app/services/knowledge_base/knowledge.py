"""知识库：建库、导入文档、切块入库、检索。

检索结合有界扫描、关键词倒排索引和语义向量分桶索引。向量候选使用原向量的
余弦相似度排序，支持多库候选合并与可选重排。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.result import affected_rows
from app.models.entities import (
    IndexJob,
    KnowledgeBase,
    KnowledgeChunk,
    KnowledgeChunkGroup,
    KnowledgeDocument,
    ToolDefinition,
)
from app.services.governance import sensitivity
from app.services.knowledge_base import originals
from app.services.knowledge_base.chunking import ChunkGroup, chunk_document
from app.services.knowledge_base.embeddings import (
    EmbeddingProvider,
    cosine,
    get_embedding_provider,
    lexical_features,
)
from app.services.knowledge_base.hybrid import bm25_scores, fuse_scores, indexed_terms, positive_ranks
from app.services.knowledge_base.index_jobs import DOC_READY
from app.services.knowledge_base.keyword_index import (
    delete_chunk_terms,
    delete_document_terms,
    index_chunk_terms,
    keyword_candidates,
)
from app.services.knowledge_base.rerank import rerank_chunks
from app.services.knowledge_base.vector_buckets import supports_vector_index, vector_bucket_keys
from app.services.knowledge_base.vector_index import delete_vector_buckets, index_vectors, vector_candidates

logger = logging.getLogger(__name__)

KNOWLEDGE_TOOL_NAME = "knowledge_search"

KNOWLEDGE_TOOL_DESCRIPTION = (
    "检索一个知识库的分块，返回带 citation 的命中。"
    "会话里已注入的片段够用时不要调它；需要多查一轮、或换关键词时再调。"
)

KNOWLEDGE_TOOL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "knowledge_base_id": {"type": "string", "minLength": 1, "maxLength": 36},
        "query": {"type": "string", "minLength": 1, "maxLength": 200},
    },
    "required": ["knowledge_base_id", "query"],
    "additionalProperties": False,
}


def ensure_knowledge_tool(db: Session) -> None:
    """给**有知识库**的租户注册 `knowledge_search`。

    没有库的租户不注册：注册一个永远查不到东西的工具，只会让模型白烧一轮。
    注册不等于可用——策略仍然 deny-by-default（见 PolicyEngine 的
    「Agent 有可读知识库」分支）。已存在就不动，听管理员的。
    """
    if not db.scalar(select(KnowledgeBase.id).limit(1)):
        return
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == KNOWLEDGE_TOOL_NAME)):
        return
    db.add(
        ToolDefinition(
            name=KNOWLEDGE_TOOL_NAME,
            description=KNOWLEDGE_TOOL_DESCRIPTION,
            input_schema=KNOWLEDGE_TOOL_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=True,
            timeout_seconds=15.0,
        )
    )
    db.flush()


def lock_knowledge_base(db: Session, base_id: str) -> None:
    # A write lock also serializes index changes on SQLite.
    result = db.execute(
        update(KnowledgeBase)
        .where(KnowledgeBase.id == base_id)
        .values(chunk_count=KnowledgeBase.chunk_count)
        .execution_options(synchronize_session=False)
    )
    if affected_rows(result) != 1:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge base not found", status_code=404)


def effective_chunk_settings(base: KnowledgeBase | None) -> tuple[int, int]:
    """库级切块配置优先，未配置（None）时回落到全局 settings。"""
    size = base.chunk_size if base is not None and base.chunk_size else settings.knowledge_chunk_size
    if base is not None and base.chunk_overlap is not None:
        overlap = base.chunk_overlap
    else:
        overlap = settings.knowledge_chunk_overlap
    size = max(100, min(int(size), 4000))
    return size, max(0, min(int(overlap), size // 2))


def rebuild_base_embeddings(db: Session, base: KnowledgeBase) -> dict[str, str | int]:
    provider = get_embedding_provider()
    base_id = base.id
    previous_model = base.embedding_model
    statement = (
        select(KnowledgeChunk.id, KnowledgeChunk.text)
        .where(KnowledgeChunk.knowledge_base_id == base_id)
        .order_by(KnowledgeChunk.id)
    )
    snapshot = db.execute(statement).all()
    # Release the read transaction before contacting the embedding service.
    db.rollback()
    vectors = provider.embed([row.text for row in snapshot])

    lock_knowledge_base(db, base_id)
    if base.embedding_model != previous_model or db.execute(statement).all() != snapshot:
        raise AppError(ErrorCode.CONFLICT, "知识库索引已变化，请重新发起整库重建", status_code=409)
    delete_vector_buckets(db, base_id=base_id)
    for row, vector in zip(snapshot, vectors, strict=True):
        db.execute(
            update(KnowledgeChunk)
            .where(KnowledgeChunk.knowledge_base_id == base_id, KnowledgeChunk.id == row.id)
            .values(embedding=vector)
        )
    if supports_vector_index(provider.name):
        index_vectors(db, base_id, ((row.id, vector) for row, vector in zip(snapshot, vectors, strict=True)))
    base.embedding_model = provider.name
    return {"embedding_model": provider.name, "chunk_count": len(snapshot)}


def correct_document_chunk(
    db: Session, *, base_id: str, document_id: str, chunk_id: str, text: str
) -> KnowledgeChunk:
    statement = select(KnowledgeChunk).where(
        KnowledgeChunk.id == chunk_id,
        KnowledgeChunk.knowledge_base_id == base_id,
        KnowledgeChunk.document_id == document_id,
    )
    chunk = db.scalar(statement)
    if chunk is None:
        raise AppError(ErrorCode.NOT_FOUND, "片段已不存在，请刷新文档片段", status_code=404)
    document = db.get(KnowledgeDocument, document_id)
    if document is None or document.index_status != DOC_READY or document.update_status == "pending":
        raise AppError(ErrorCode.CONFLICT, "文档正在更新，请稍后重试", status_code=409)
    if text == chunk.text:
        return chunk

    provider = get_embedding_provider()
    _assert_same_embedding(db, base_id, provider)
    # Avoid holding a database transaction open during an online embedding request.
    db.rollback()
    (vector,) = provider.embed([text])
    lock_knowledge_base(db, base_id)
    _assert_same_embedding(db, base_id, provider)
    chunk = db.scalar(statement)
    document = db.get(KnowledgeDocument, document_id)
    if (
        chunk is None
        or document is None
        or document.index_status != DOC_READY
        or document.update_status == "pending"
    ):
        raise AppError(ErrorCode.CONFLICT, "文档正在更新或片段已变化，请刷新后重试", status_code=409)
    corrected = KnowledgeChunk(
        knowledge_base_id=base_id,
        document_id=document_id,
        seq=chunk.seq,
        page_number=chunk.page_number,
        section=chunk.section,
        text=text,
        embedding=vector,
        parent_seq=chunk.parent_seq,
        overlap_chars=chunk.overlap_chars,
    )
    delete_chunk_terms(db, chunk.id)
    delete_vector_buckets(db, base_id=base_id, chunk_id=chunk.id)
    db.delete(chunk)
    db.flush()
    db.add(corrected)
    db.flush()
    _refresh_group_text(db, document_id=document_id, parent_seq=corrected.parent_seq)
    index_chunk_terms(db, [corrected])
    if supports_vector_index(provider.name):
        index_vectors(db, base_id, [(corrected.id, vector)])
    return corrected


def _refresh_group_text(db: Session, *, document_id: str, parent_seq: int | None) -> None:
    """片段被修正后按同组子块重新拼父段文本。"""
    if parent_seq is None:
        return
    group = db.scalar(
        select(KnowledgeChunkGroup).where(
            KnowledgeChunkGroup.document_id == document_id,
            KnowledgeChunkGroup.seq == parent_seq,
        )
    )
    if group is None:
        return
    members = db.scalars(
        select(KnowledgeChunk)
        .where(
            KnowledgeChunk.document_id == document_id,
            KnowledgeChunk.parent_seq == parent_seq,
        )
        .order_by(KnowledgeChunk.seq, KnowledgeChunk.id)
    ).all()
    parts: list[str] = []
    for member in members:
        skip = max(0, min(member.overlap_chars, len(member.text)))
        parts.append(member.text if not parts else member.text[skip:])
    group.text = "\n".join(part for part in parts if part)


@dataclass
class _RankedGroup:
    """检索候选中同一父段的聚合结果。"""

    index: int
    score: float
    members: list[int]


@dataclass(frozen=True)
class RetrievalHit:
    chunk_id: str
    document_id: str
    document_name: str
    seq: int
    text: str
    score: float
    # 本次检索内的引用编号（如 "[1]"）。只在同一次结果里有意义，用于让模型标注来源。
    citation: str = ""
    knowledge_base_id: str = ""
    page_number: int | None = None
    section: str = ""
    # 命中子块的原文（text 可能是父段全文）与父段分组信息。
    matched_text: str = ""
    parent_seq: int | None = None
    parent_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "citation": self.citation,
            "document": self.document_name,
            "seq": self.seq,
            "score": round(self.score, 4),
            "text": self.text,
            "page_number": self.page_number,
            "section": self.section,
            "matched_text": self.matched_text,
            "parent_seq": self.parent_seq,
            "parent_reason": self.parent_reason,
        }


def replace_document_chunks(
    db: Session,
    document: KnowledgeDocument,
    text: str,
    *,
    pages: list[tuple[int, str]] | None = None,
) -> int:
    """把文档的检索块换成按 `text` 切出来的新块，返回块数。

    **幂等**：先删掉这个文档已有的块再写新的。重新索引（失败重试、
    换了 OCR 引擎再来一次）走的就是这条路径——不先删就会留下两份块，
    检索时同一个句子被召回两次，知识库的 chunk_count 也会越滚越大。
    """
    knowledge_base = db.get(KnowledgeBase, document.knowledge_base_id)
    chunk_size, chunk_overlap = effective_chunk_settings(knowledge_base)
    sections: list[tuple[int | None, str]] = (
        [(index, body) for index, body in pages] if pages is not None else [(None, text)]
    )
    parents: list[tuple[int | None, ChunkGroup]] = [
        (page_index + 1 if page_index is not None else None, group)
        for page_index, body in sections
        for group in chunk_document(body, size=chunk_size, overlap=chunk_overlap)
    ]
    chunk_specs: list[tuple[int | None, str, str, int, int]] = []
    parent_specs: list[tuple[int | None, ChunkGroup]] = []
    for page_number, group in parents:
        parent_seq = len(parent_specs)
        parent_specs.append((page_number, group))
        for piece in group.chunks:
            chunk_specs.append(
                (page_number, group.section, piece.text, piece.overlap_chars, parent_seq)
            )
    if not chunk_specs:
        raise AppError(ErrorCode.VALIDATION_ERROR, "文档内容为空，无法切块", status_code=422)

    provider = get_embedding_provider()
    vectors = provider.embed([spec[2] for spec in chunk_specs])
    lock_knowledge_base(db, document.knowledge_base_id)
    old_count = (
        db.scalar(
            select(func.count()).select_from(KnowledgeChunk).where(KnowledgeChunk.document_id == document.id)
        )
        or 0
    )
    if knowledge_base is not None:
        db.refresh(knowledge_base)
    if knowledge_base is not None and knowledge_base.embedding_model != provider.name:
        other_chunk = db.scalar(
            select(KnowledgeChunk.id)
            .where(
                KnowledgeChunk.knowledge_base_id == document.knowledge_base_id,
                KnowledgeChunk.document_id != document.id,
            )
            .limit(1)
        )
        if other_chunk is not None:
            _assert_same_embedding(db, document.knowledge_base_id, provider)
    if old_count:
        delete_document_terms(db, document.id)
        delete_vector_buckets(db, base_id=document.knowledge_base_id, document_id=document.id)
        db.execute(
            delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document.id),
            execution_options={"synchronize_session": False},
        )
    db.execute(
        delete(KnowledgeChunkGroup).where(KnowledgeChunkGroup.document_id == document.id),
        execution_options={"synchronize_session": False},
    )

    db.add_all(
        [
            KnowledgeChunkGroup(
                knowledge_base_id=document.knowledge_base_id,
                document_id=document.id,
                seq=seq,
                section=group.section,
                reason=group.reason,
                text=group.text,
            )
            for seq, (_page_number, group) in enumerate(parent_specs)
        ]
    )
    pending_chunks = [
        KnowledgeChunk(
            knowledge_base_id=document.knowledge_base_id,
            document_id=document.id,
            seq=index,
            text=chunk,
            page_number=page_number,
            section=section,
            embedding=vector,
            parent_seq=parent_seq,
            overlap_chars=overlap_chars,
        )
        for index, ((page_number, section, chunk, overlap_chars, parent_seq), vector) in enumerate(
            zip(chunk_specs, vectors, strict=True)
        )
    ]
    db.add_all(pending_chunks)
    index_chunk_terms(db, pending_chunks)
    if supports_vector_index(provider.name):
        index_vectors(db, document.knowledge_base_id, ((chunk.id, chunk.embedding) for chunk in pending_chunks))

    if knowledge_base is not None:
        knowledge_base.embedding_model = provider.name
        knowledge_base.chunk_count = max(0, (knowledge_base.chunk_count or 0) - old_count + len(pending_chunks))
    document.chunk_count = len(pending_chunks)
    return len(pending_chunks)


def add_document(
    db: Session,
    *,
    knowledge_base: KnowledgeBase,
    name: str,
    content: str,
    folder_path: str = "",
    sensitivity_level: str | None = None,
) -> KnowledgeDocument:
    """导入纯文本文档：建文档 + 切块入库，一次完成。

    纯文本没有「慢的那一步」——内容已经在手里，切块和向量化都是本地
    毫秒级操作。入队只会让用户多等一轮轮询，没有任何收益，所以这条
    路径保持同步。**文件上传**才是慢路径，走索引队列。

    级别继承：显式给了就用显式值（`source=manual`），否则继承知识库
    （`source=inherited`）。继承发生在**建文档时**而不是检索时，
    这样文档离开所在库（移动、导出）也不会掉级别。
    """
    if sensitivity_level is not None:
        level = sensitivity.normalize(sensitivity_level)
        level_source = "manual"
    else:
        level = sensitivity.normalize_or(getattr(knowledge_base, "sensitivity", None), sensitivity.default_level())
        level_source = "inherited"
    document = KnowledgeDocument(
        knowledge_base_id=knowledge_base.id,
        name=name,
        folder_path=folder_path,
        content=content,
        editable_text=True,
        index_status=DOC_READY,
        sensitivity=level,
        sensitivity_source=level_source,
    )
    db.add(document)
    db.flush()
    replace_document_chunks(db, document, content)
    db.flush()
    return document


def search_chunks(
    db: Session,
    *,
    knowledge_base_id: str,
    query: str,
    limit: int | None = None,
    diagnostics: dict[str, Any] | None = None,
    additional_base_ids: tuple[str, ...] = (),
    skip_incompatible: bool = False,
    category: str = "",
    source: str = "",
    tags: tuple[str, ...] = (),
    name_contains: str = "",
) -> list[RetrievalHit]:
    query = (query or "").strip()
    if not query:
        return []

    top_k = max(1, min(limit or runtime_config.get_setting("knowledge_top_k"), 20))
    provider = get_embedding_provider()
    remote = provider.name.startswith("remote:")
    semantic_provider = supports_vector_index(provider.name)
    hybrid = settings.knowledge_ranking == "hybrid"
    use_vectors = remote or hybrid or settings.knowledge_ranking == "vector"
    semantic_ranking = use_vectors and semantic_provider
    scan_started = perf_counter()
    # 换过嵌入实现的老库必须先说清楚，而不是静默算出一个「全空」的结果。
    rows: list[KnowledgeChunk] = []
    truncated = False
    scanned_count = 0
    indexed_count = 0
    vector_indexed_count = 0
    scan_limit = settings.knowledge_max_scan_chunks
    keyword_limit = max(0, min(settings.knowledge_keyword_candidate_limit, 500))
    vector_limit = max(0, min(settings.knowledge_vector_candidate_limit, 500))
    query_terms = sorted(indexed_terms(query), key=lambda term: (-len(term), term))[:128]
    query_vector: list[float] | None = None
    bucket_keys: list[int] = []
    embedding_seconds = 0.0
    category, source, name_contains = category.strip(), source.strip(), name_contains.strip()
    normalized_tags = tuple(tag.strip() for tag in tags if tag.strip())
    for base_id in dict.fromkeys((knowledge_base_id, *additional_base_ids)):
        try:
            _assert_same_embedding(db, base_id, provider)
            statement = select(KnowledgeChunk).where(KnowledgeChunk.knowledge_base_id == base_id)
            if category or source or tags or name_contains:
                document_ids = _matching_document_ids(
                    db,
                    base_id,
                    category=category,
                    source=source,
                    tags=normalized_tags,
                    name_contains=name_contains,
                )
                if not document_ids:
                    continue
                statement = statement.where(KnowledgeChunk.document_id.in_(document_ids))
            batch = db.scalars(
                statement.order_by(KnowledgeChunk.document_id, KnowledgeChunk.seq).limit(
                    scan_limit + (1 if diagnostics is not None else 0)
                )
            ).all()
            indexed = (
                keyword_candidates(db, statement, base_id, query_terms, keyword_limit)
                if keyword_limit and (hybrid or not use_vectors)
                else []
            )
            approximate = []
            if semantic_ranking and vector_limit and batch:
                if query_vector is None:
                    started = perf_counter()
                    query_vector = provider.embed([query])[0]
                    embedding_seconds = perf_counter() - started
                    bucket_keys = vector_bucket_keys(query_vector)
                approximate = vector_candidates(db, statement, base_id, bucket_keys, vector_limit)
            _assert_same_embedding(db, base_id, provider)
        except AppError as exc:
            if not skip_incompatible or exc.status_code != 409:
                raise
            continue
        truncated |= len(batch) > scan_limit
        scanned = batch[:scan_limit]
        seen_ids = {row.id for row in scanned}
        supplemental = [row for row in indexed if row.id not in seen_ids]
        seen_ids.update(row.id for row in supplemental)
        semantic_supplement = [row for row in approximate if row.id not in seen_ids]
        scanned_count += len(scanned)
        indexed_count += len(supplemental)
        vector_indexed_count += len(semantic_supplement)
        rows.extend(scanned)
        rows.extend(supplemental)
        rows.extend(semantic_supplement)
    if diagnostics is not None:
        diagnostics.update(
            mode="hybrid" if hybrid else "vector" if use_vectors else "lexical",
            scanned_chunks=scanned_count,
            indexed_candidates=indexed_count,
            vector_indexed_candidates=vector_indexed_count,
            scan_truncated=truncated,
            scan_ms=round(max(0, perf_counter() - scan_started - embedding_seconds) * 1000, 2),
        )
    if not rows:
        return []

    if query_vector is None:
        started = perf_counter()
        query_vector = provider.embed([query])[0] if use_vectors else []
        if use_vectors:
            embedding_seconds = perf_counter() - started
    ranking_started = perf_counter()
    minimum_score = settings.knowledge_remote_embedding_min_score if remote else (0.3 if semantic_ranking else 0.0)
    if hybrid:
        keyword = bm25_scores(query, [row.text for row in rows])
        vector_minimum = minimum_score if remote else 0.3
        semantic = []
        for index, row in enumerate(rows):
            score = cosine(query_vector, list(row.embedding or []))
            has_signal = provider.name != "local-hash-v1" or keyword[index] > 0
            semantic.append(score if has_signal and score >= vector_minimum else 0.0)
        keyword_ranks = positive_ranks(keyword)
        semantic_ranks = positive_ranks(semantic)
        ranked = fuse_scores(keyword, keyword_ranks, semantic_ranks)
    else:
        query_features = lexical_features(query)
        ranked = []
        for index, row in enumerate(rows):
            overlap = len(query_features & lexical_features(row.text)) if not semantic_ranking else 0
            if not semantic_ranking and not overlap and (not use_vectors or query_features):
                continue
            score = (
                cosine(query_vector, list(row.embedding or []))
                if use_vectors
                else overlap / max(1, len(query_features))
            )
            if score > 0 and score >= minimum_score:
                ranked.append((index, score))
        ranked.sort(key=lambda item: item[1], reverse=True)

    if additional_base_ids:
        seen: set[str] = set()
        unique = []
        for index, score in ranked:
            text = rows[index].text.strip()
            if text not in seen:
                seen.add(text)
                unique.append((index, score))
        ranked = unique

    ranking_ms = round((perf_counter() - ranking_started) * 1000, 2)
    candidate_count = len(ranked)
    rerank_status = "disabled"
    rerank_ms = 0.0
    if settings.knowledge_rerank_enabled and len(ranked) > 1:
        candidates = ranked[: max(top_k, min(settings.knowledge_rerank_candidates, 50))]
        started = perf_counter()
        order = rerank_chunks(query, [rows[index].text for index, _ in candidates])
        rerank_ms = round((perf_counter() - started) * 1000, 2)
        rerank_status = "applied" if order is not None else "fallback"
        if order is not None:
            ranked = [candidates[index] for index in order]
    elif settings.knowledge_rerank_enabled:
        rerank_status = "skipped"

    # 按父段聚合候选：组内最高分参与排序，顺序沿用重排后的首次出现位置。
    grouped: list[_RankedGroup] = []
    positions: dict[tuple[object, ...], int] = {}
    for index, score in ranked:
        row = rows[index]
        key: tuple[object, ...] = (
            (row.knowledge_base_id, row.document_id, row.parent_seq)
            if row.parent_seq is not None
            else ("chunk", row.id)
        )
        position = positions.get(key)
        if position is None:
            positions[key] = len(grouped)
            grouped.append(_RankedGroup(index=index, score=score, members=[index]))
            continue
        current = grouped[position]
        current.members.append(index)
        if (score, -row.seq) > (current.score, -rows[current.index].seq):
            current.index = index
            current.score = score

    parent_cache: dict[tuple[str, str, int], tuple[str, str] | None] = {}
    hits: list[RetrievalHit] = []
    hit_groups: list[_RankedGroup] = []
    seen_texts: set[str] = set()
    for group in grouped:
        if len(hits) >= top_k:
            break
        row = rows[group.index]
        parent: tuple[str, str] | None = None
        if row.parent_seq is not None:
            cache_key = (row.knowledge_base_id, row.document_id, row.parent_seq)
            if cache_key not in parent_cache:
                parent_row = db.scalar(
                    select(KnowledgeChunkGroup).where(
                        KnowledgeChunkGroup.knowledge_base_id == row.knowledge_base_id,
                        KnowledgeChunkGroup.document_id == row.document_id,
                        KnowledgeChunkGroup.seq == row.parent_seq,
                    )
                )
                parent_cache[cache_key] = (
                    (parent_row.text, parent_row.reason) if parent_row is not None else None
                )
            parent = parent_cache[cache_key]
        text = parent[0] if parent and parent[0].strip() else row.text
        if additional_base_ids:
            normalized = text.strip()
            if normalized in seen_texts:
                continue
            seen_texts.add(normalized)
        hit_groups.append(group)
        hits.append(
            RetrievalHit(
                chunk_id=row.id,
                document_id=row.document_id,
                document_name="",
                seq=row.seq,
                text=text,
                score=group.score,
                citation=f"[{len(hits) + 1}]",
                knowledge_base_id=row.knowledge_base_id,
                page_number=row.page_number,
                section=row.section,
                matched_text=row.text,
                parent_seq=row.parent_seq,
                parent_reason=parent[1] if parent else "",
            )
        )

    if diagnostics is not None:
        diagnostics.update(
            embedding_ms=round(embedding_seconds * 1000, 2),
            ranking_ms=ranking_ms,
            candidates=candidate_count,
            rerank_status=rerank_status,
            rerank_ms=rerank_ms,
        )
        if hybrid:
            diagnostics.update(
                keyword_candidates=len(keyword_ranks),
                semantic_candidates=len(semantic_ranks),
                hits=[
                    {
                        "keyword_rank": keyword_ranks.get(group.index),
                        "semantic_rank": semantic_ranks.get(group.index),
                    }
                    for group in hit_groups
                ],
            )
    document_names = _document_names(db, {hit.document_id for hit in hits})
    return [
        replace(hit, document_name=document_names.get(hit.document_id, "未命名文档")) for hit in hits
    ]


def _assert_same_embedding(
    db: Session,
    knowledge_base_id: str,
    provider: EmbeddingProvider,
) -> None:
    """库里的向量必须和当前 provider 是同一个实现算出来的。

    **不匹配直接报错**：换嵌入实现后，老库里的向量和新的查询向量不在一个
    空间里，算出来的余弦没有意义。以前这里是静默的——维度不等时
    `cosine()` 返回 0.0，检索「全空但不报错」，用户完全看不出发生了什么。

    库里记的是建库时用的实现（`knowledge_bases.embedding_model`），
    重新索引文档会把它更新成当前实现。
    """
    model = db.scalar(select(KnowledgeBase.embedding_model).where(KnowledgeBase.id == knowledge_base_id))
    recorded = (model or "").strip()
    if not recorded or recorded == provider.name:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        f"这个知识库是用另一个嵌入实现建的（库里记的是 {recorded}，当前是 "
        f"{provider.name}），需要重建索引后才能检索",
        status_code=409,
    )


def _matching_document_ids(
    db: Session,
    base_id: str,
    *,
    category: str,
    source: str,
    tags: tuple[str, ...],
    name_contains: str,
) -> list[str]:
    conditions = [KnowledgeDocument.knowledge_base_id == base_id]
    if category:
        conditions.append(KnowledgeDocument.category == category)
    if source:
        conditions.append(KnowledgeDocument.source == source)
    if name_contains:
        conditions.append(KnowledgeDocument.name.contains(name_contains))
    if not tags:
        return list(db.scalars(select(KnowledgeDocument.id).where(*conditions)).all())
    documents = db.scalars(select(KnowledgeDocument).where(*conditions)).all()
    return [document.id for document in documents if all(tag in (document.tags or []) for tag in tags)]


def _document_names(db: Session, document_ids: set[str]) -> dict[str, str]:
    if not document_ids:
        return {}
    rows = db.execute(
        select(KnowledgeDocument.id, KnowledgeDocument.name).where(KnowledgeDocument.id.in_(document_ids))
    ).all()
    return {row[0]: row[1] for row in rows}


def delete_document(db: Session, document: KnowledgeDocument) -> None:
    lock_knowledge_base(db, document.knowledge_base_id)
    delete_document_terms(db, document.id)
    delete_vector_buckets(db, base_id=document.knowledge_base_id, document_id=document.id)
    db.execute(
        delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document.id),
        execution_options={"synchronize_session": False},
    )
    db.execute(
        delete(KnowledgeChunkGroup).where(KnowledgeChunkGroup.document_id == document.id),
        execution_options={"synchronize_session": False},
    )
    # 索引任务一并清掉。SQLite 默认不强制外键，不能指望 ON DELETE CASCADE——
    # 留着孤儿任务的话，worker 会去处理一个已经不存在的文档。
    db.execute(
        delete(IndexJob).where(IndexJob.document_id == document.id),
        execution_options={"synchronize_session": False},
    )
    knowledge_base = db.get(KnowledgeBase, document.knowledge_base_id)
    if knowledge_base is not None:
        knowledge_base.chunk_count = max(0, (knowledge_base.chunk_count or 0) - (document.chunk_count or 0))
    # 原件是长期保留的：文档没了就不能把它留在存储后端里（开关关着时是空操作）。
    # 删除本身不抛错——存储短暂不可用不该让「删文档」失败，见 originals.delete()。
    originals.delete(document)
    db.delete(document)


def list_visible_bases(db: Session, *, limit: int = 50, offset: int = 0) -> tuple[list[KnowledgeBase], int]:
    """列出**用户可见**的知识库：系统库（产物索引）不出现在列表里。

    系统库装的是产物正文，不是用户上传的文档，所以不占用户的知识库列表。
    **检索照常**——系统库里的文档照样能被搜到、照样能被模型检索。
    """
    total = (
        db.scalar(select(func.count()).select_from(KnowledgeBase).where(KnowledgeBase.is_system.is_(False))) or 0
    )
    items = db.scalars(
        select(KnowledgeBase)
        .where(KnowledgeBase.is_system.is_(False))
        .order_by(KnowledgeBase.created_at.desc(), KnowledgeBase.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(items), total


def agent_allowed(base: KnowledgeBase, agent_id: str | None) -> bool:
    """读取门：allowlist 为空表示不限制；否则只有列出的 Agent 能检索。

    只约束**模型侧**（工具调用）。租户成员在界面上检索全部知识库是合理的——
    他们本来就能看到全部数据。
    """
    allowed = [str(item) for item in (base.allowed_agent_ids or [])]
    if not allowed:
        return True
    return bool(agent_id) and agent_id in allowed
