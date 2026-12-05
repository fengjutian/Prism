"""手工文档（USER.md / MEMORY.md）的语义对账。

强记忆的旧实现是「人工资料 vs 自动记忆」的词法重合打分；现在交给库里真正的
对账流水线：同一主体、互斥、有原文引用才软失效旧原子并生成替换候选，不确定就
不动。这里只做 HTTP 与权限，判定规则在 ``prism_memory``。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.memory_store.library import LibraryStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["memory"], dependencies=[Depends(get_principal)])


def _agent(db: Session, principal: Principal, agent_id: str) -> Agent:
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    return agent


@router.get("/agents/{agent_id}/memory-policy/review-status")
def manual_document_review_status(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """只读状态：文档有没有被核对过、还剩多少条待查。不调模型。"""
    agent = _agent(db, principal, agent_id)
    store = LibraryStore(db, agent.tenant_id)
    documents = store.manual_documents(agent_id, agent.memory_policy or {})
    return store.review_status(agent_id=agent_id, documents=documents)


@router.post("/agents/{agent_id}/memory-policy/reconcile")
def reconcile_manual_documents(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """显式对账一次：会调用模型，结果写入候选与 journal，供人工审阅。"""
    agent = _agent(db, principal, agent_id)
    store = LibraryStore(db, agent.tenant_id)
    documents = store.manual_documents(agent_id, agent.memory_policy or {})
    if not any(text.strip() for text in documents.values()):
        raise AppError(ErrorCode.VALIDATION_ERROR, "先填写资料再对账", status_code=422)

    try:
        result = store.reconcile(agent_id=agent_id, documents=documents, model=agent.model)
    except Exception as exc:  # noqa: BLE001 - 模型不可用要变成可读的 502
        logger.exception("memory reconcile failed")
        raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "对账失败", status_code=502) from exc

    AuditService(db).record(
        action="memory.policy.reconcile",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="手工资料语义对账",
        detail={"status": result.get("status") if isinstance(result, dict) else None},
    )
    db.commit()
    return result
