"""提炼候选（L1）的列举与裁决。

从 ``memory.py`` 拆出来：端点模块超过 400 行会被平台契约测试拦下，而候选本来
就是独立资源（库里的 Candidate），不该和记忆 CRUD 挤在一个文件里。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.schemas.dto import ErrorEnvelope, MemoryCandidateRead
from app.services.audit.service import AuditService
from app.services.memory_store.library import LibraryStore

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
}

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["memory"], dependencies=[Depends(get_principal)])


@router.get("/memories/candidates", response_model=list[MemoryCandidateRead], responses=_ERRORS)
def list_memory_candidates(
    agent_id: str = Query(..., min_length=1),
    status_filter: str = Query(default="pending", alias="status", max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出某个 Agent 的提炼候选；默认只看待审（pending）。"""
    get_or_404(db, Agent, agent_id, "Agent")
    store = LibraryStore(db, principal.tenant_id)
    return [
        MemoryCandidateRead(
            id=item.id,
            title=item.title,
            assertion=item.assertion,
            quote=item.quote,
            status=item.status,
            confidence=item.confidence,
            importance=item.importance,
            subject=item.subject,
            created_at=item.created_at,
        )
        for item in store.candidates(agent_id=agent_id, status=status_filter, limit=limit)
    ]


@router.get("/agents/{agent_id}/memory-review")
def memory_review_queue(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """统一的待审队列：事实候选（晋升/丢弃）+ 召回冲突（保留/暂停）。"""
    agent = get_or_404(db, Agent, agent_id, "Agent")
    store = LibraryStore(db, agent.tenant_id)
    return {"items": store.review_queue(agent_id, agent.memory_policy or {})}


@router.post("/memories/candidates/{candidate_id}/promote", responses=_ERRORS)
async def promote_memory_candidate(
    candidate_id: str,
    agent_id: str = Query(..., min_length=1),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """把候选晋升成原子事实：走库的 5 项检查（重复 / 冲突 / 替代）。"""
    get_or_404(db, Agent, agent_id, "Agent")
    store = LibraryStore(db, principal.tenant_id)
    try:
        result = await store.apromote_candidate(agent_id=agent_id, candidate_id=candidate_id)
    except AppError as exc:
        if exc.code == ErrorCode.GUARDRAIL_BLOCKED:
            db.commit()
        raise
    if result is None:
        raise AppError(ErrorCode.NOT_FOUND, "Candidate not found", status_code=404)
    AuditService(db).record(
        action="memory.candidate.promote",
        actor=principal_actor(principal),
        resource=f"memory-candidate:{candidate_id}",
        decision="allow",
        reason="晋升提炼候选",
        detail=result,
    )
    db.commit()
    return result


@router.post("/memories/candidates/{candidate_id}/reject", responses=_ERRORS)
def reject_memory_candidate(
    candidate_id: str,
    agent_id: str = Query(..., min_length=1),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    store = LibraryStore(db, principal.tenant_id)
    if not store.reject_candidate(agent_id=agent_id, candidate_id=candidate_id):
        raise AppError(ErrorCode.NOT_FOUND, "Candidate not found", status_code=404)
    AuditService(db).record(
        action="memory.candidate.reject",
        actor=principal_actor(principal),
        resource=f"memory-candidate:{candidate_id}",
        decision="allow",
        reason="丢弃提炼候选",
        detail={},
    )
    db.commit()
    return {"status": "rejected"}
