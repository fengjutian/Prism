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
