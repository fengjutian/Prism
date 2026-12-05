"""记忆的统计与存储占用（M4 运维面）。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.api.helpers import get_or_404
from app.core.security import READ, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.services.memory_store.library import LibraryStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["memory"], dependencies=[Depends(get_principal)])


@router.get("/memories/stats")
def memory_stats(
    agent_id: str | None = Query(default=None),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """各层数量：原子 / 待审候选 / 证据 / 情景。带 agent_id 只看该 Agent + 租户级。"""
    if agent_id:
        get_or_404(db, Agent, agent_id, "Agent")
    return LibraryStore(db, principal.tenant_id).stats(agent_id=agent_id)


@router.get("/memories/storage")
def memory_storage(
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return LibraryStore(db, principal.tenant_id).storage()


@router.get("/memories/episodes")
def memory_episodes(
    agent_id: str = Query(..., min_length=1),
    limit: int = Query(default=20, ge=1, le=100),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """情景（L2.5）：用户经历过的事与情绪，不参与事实晋升。"""
    get_or_404(db, Agent, agent_id, "Agent")
    items = LibraryStore(db, principal.tenant_id).episodes(agent_id=agent_id, limit=limit)
    return {"items": items, "total": len(items)}


@router.get("/memories/journal")
def memory_journal(
    agent_id: str = Query(..., min_length=1),
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """日志（L4）：晋升 / 废弃 / 修正的追加式审计，只读。"""
    get_or_404(db, Agent, agent_id, "Agent")
    items = LibraryStore(db, principal.tenant_id).journal(agent_id=agent_id, limit=limit)
    return {"items": items, "total": len(items)}
