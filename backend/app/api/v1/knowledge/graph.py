"""知识图谱：构建、进度、视图与检索。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.knowledge.common import _ERRORS
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase
from app.schemas.knowledge import (
    KnowledgeGraphAliasCreate,
    KnowledgeGraphAliasPreview,
    KnowledgeGraphAliasRead,
    KnowledgeGraphAliasSuggestion,
    KnowledgeGraphCommunityRead,
    KnowledgeGraphCoreferenceGroup,
    KnowledgeGraphCoreferenceRequest,
    KnowledgeGraphEntityDetail,
    KnowledgeGraphJobRead,
    KnowledgeGraphSearchRequest,
    KnowledgeGraphSearchResponse,
    KnowledgeGraphStats,
    KnowledgeGraphStatus,
    KnowledgeGraphView,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base import graph, graph_aliases, graph_coref, graph_reports

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


def _base(db: Session, principal: Principal, base_id: str, action: str) -> KnowledgeBase:
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action=action, resource_type="knowledge_base", resource=base)
    return base


@router.post(
    "/knowledge-bases/{base_id}/graph/build",
    response_model=KnowledgeGraphJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
def build_graph(
    base_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "write")
    if not settings.knowledge_graph_enabled:
        raise AppError(
            ErrorCode.CONFLICT,
            "知识图谱未启用（需设置 KNOWLEDGE_GRAPH_ENABLED=true）",
            status_code=409,
        )
    job = graph.enqueue_graph_job(db, base_id)
    body = KnowledgeGraphJobRead.model_validate(job)
    AuditService(db).record(
        action="knowledge.graph.build",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base_id}",
        decision="allow",
        reason="排队构建知识图谱",
        detail={"job_id": job.id, "total_documents": job.total_documents},
    )
    db.commit()
    return body


@router.get(
    "/knowledge-bases/{base_id}/graph/status",
    response_model=KnowledgeGraphStatus,
    responses=_ERRORS,
)
def graph_status(
    base_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    job = graph.latest_graph_job(db, base_id)
    community_job = graph.latest_graph_job(db, base_id, kind="communities")
    return KnowledgeGraphStatus(
        job=KnowledgeGraphJobRead.model_validate(job) if job is not None else None,
        community_job=(KnowledgeGraphJobRead.model_validate(community_job) if community_job is not None else None),
        stats=KnowledgeGraphStats.model_validate(graph.graph_stats(db, base_id, principal=principal)),
    )


@router.get(
    "/knowledge-bases/{base_id}/graph",
    response_model=KnowledgeGraphView,
    responses=_ERRORS,
)
def graph_view(
    base_id: str,
    limit: int = Query(80, ge=1, le=300),
    search: str = Query("", max_length=200),
    category: str = Query("", max_length=120),
    source: str = Query("", max_length=500),
    document_id: str = Query("", max_length=36),
    created_after: datetime | None = Query(None),
    created_before: datetime | None = Query(None),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    return KnowledgeGraphView.model_validate(
        graph.graph_view(
            db,
            base_id,
            limit=limit,
            search=search,
            principal=principal,
            category=category,
            source=source,
            document_id=document_id,
            created_after=created_after,
            created_before=created_before,
        )
    )


@router.post(
    "/knowledge-bases/{base_id}/graph/search",
    response_model=KnowledgeGraphSearchResponse,
    responses=_ERRORS,
)
def graph_search(
    base_id: str,
    payload: KnowledgeGraphSearchRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    return KnowledgeGraphSearchResponse.model_validate(
        graph.graph_search(
            db,
            base_id,
            payload.query,
            limit=payload.limit,
            principal=principal,
            labels=payload.labels,
            max_hops=payload.max_hops,
            category=payload.category,
            source=payload.source,
            document_id=payload.document_id,
            created_after=payload.created_after,
            created_before=payload.created_before,
        )
    )


@router.get(
    "/knowledge-bases/{base_id}/graph/entities",
    response_model=KnowledgeGraphEntityDetail,
    responses=_ERRORS,
)
def graph_entity(
    base_id: str,
    name: str = Query(min_length=1, max_length=255),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    detail = graph.graph_entity(db, base_id, name, principal=principal)
    if detail is None:
        raise AppError(ErrorCode.NOT_FOUND, "知识图谱实体不存在", status_code=404)
    return KnowledgeGraphEntityDetail.model_validate(detail)


@router.get(
    "/knowledge-bases/{base_id}/graph/aliases",
    response_model=list[KnowledgeGraphAliasRead],
    responses=_ERRORS,
)
def list_graph_aliases(
    base_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    return graph_aliases.list_aliases(db, base_id)


@router.get(
    "/knowledge-bases/{base_id}/graph/aliases/suggestions",
    response_model=list[KnowledgeGraphAliasSuggestion],
    responses=_ERRORS,
)
def suggest_graph_aliases(
    base_id: str,
    name: str = Query(min_length=1, max_length=255),
    limit: int = Query(8, ge=1, le=30),
    include_vector: bool = Query(True),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    return graph_aliases.suggest_aliases(
        db,
        base_id=base_id,
        name=name,
        limit=limit,
        include_vector=include_vector,
        principal=principal,
    )


@router.post(
    "/knowledge-bases/{base_id}/graph/aliases/preview",
    response_model=KnowledgeGraphAliasPreview,
    responses=_ERRORS,
)
def preview_graph_alias(
    base_id: str,
    payload: KnowledgeGraphAliasCreate,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    return graph_aliases.merge_preview(
        db,
        base_id=base_id,
        alias_name=payload.alias_name,
        canonical_name=payload.canonical_name,
        principal=principal,
    )


@router.post(
    "/knowledge-bases/{base_id}/graph/coreference/suggest",
    response_model=list[KnowledgeGraphCoreferenceGroup],
    responses=_ERRORS,
)
async def suggest_graph_coreference(
    base_id: str,
    payload: KnowledgeGraphCoreferenceRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    groups = await graph_coref.suggest_groups(
        db,
        base_id,
        principal=principal,
        model=payload.model,
    )
    return [KnowledgeGraphCoreferenceGroup.model_validate(group) for group in groups]


@router.post(
    "/knowledge-bases/{base_id}/graph/aliases",
    response_model=KnowledgeGraphAliasRead,
    responses=_ERRORS,
)
def upsert_graph_alias(
    base_id: str,
    payload: KnowledgeGraphAliasCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "write")
    alias = graph_aliases.upsert_alias(
        db,
        base_id=base_id,
        alias_name=payload.alias_name,
        canonical_name=payload.canonical_name,
    )
    AuditService(db).record(
        action="knowledge.graph.alias.upsert",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base_id}",
        decision="allow",
        reason="设置知识图谱实体别名",
        detail={"alias": alias.alias_name, "canonical": alias.canonical_name},
    )
    graph.schedule_rebuild_if_present(db, base_id)
    db.commit()
    return alias


@router.delete(
    "/knowledge-bases/{base_id}/graph/aliases/{alias_key}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_graph_alias(
    base_id: str,
    alias_key: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "write")
    if not graph_aliases.delete_alias(db, base_id=base_id, alias_key=alias_key):
        raise AppError(ErrorCode.NOT_FOUND, "知识图谱实体别名不存在", status_code=404)
    AuditService(db).record(
        action="knowledge.graph.alias.delete",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base_id}",
        decision="allow",
        reason="删除知识图谱实体别名",
        detail={"alias_key": alias_key},
    )
    graph.schedule_rebuild_if_present(db, base_id)
    db.commit()
    return None


@router.get(
    "/knowledge-bases/{base_id}/graph/communities",
    response_model=list[KnowledgeGraphCommunityRead],
    responses=_ERRORS,
)
def list_graph_communities(
    base_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "read")
    return graph_reports.list_communities(db, base_id, principal=principal)


@router.post(
    "/knowledge-bases/{base_id}/graph/communities/build",
    response_model=KnowledgeGraphJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
def build_graph_communities(
    base_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _base(db, principal, base_id, "write")
    if not settings.knowledge_graph_enabled:
        raise AppError(
            ErrorCode.CONFLICT,
            "知识图谱未启用（需设置 KNOWLEDGE_GRAPH_ENABLED=true）",
            status_code=409,
        )
    if not graph.graph_exists(db, base_id):
        raise AppError(ErrorCode.CONFLICT, "请先构建知识图谱，再生成社区摘要", status_code=409)
    job = graph.enqueue_community_job(db, base_id)
    body = KnowledgeGraphJobRead.model_validate(job)
    AuditService(db).record(
        action="knowledge.graph.communities.build",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base_id}",
        decision="allow",
        reason="排队生成知识图谱社区摘要",
        detail={"job_id": job.id},
    )
    db.commit()
    return body
