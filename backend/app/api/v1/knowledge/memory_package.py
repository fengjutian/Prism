"""整包迁移：``.hmpkg``（zip）里带 L0-L4，证据链不会断。

与 ``/memories/export`` 的 JSON 互补：JSON 是「人可读、可跨租户手工传递」的逻辑
视图；``.hmpkg`` 是「换实例、换后端也完整」的快照包。两者都只覆盖所选 Agent 的
命名空间，租户级记忆不打包。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.services.audit.service import AuditService
from app.services.memory_store.library import LibraryStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["memory"], dependencies=[Depends(get_principal)])


@router.get("/agents/{agent_id}/memories/package")
def export_memory_package(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    store = LibraryStore(db, agent.tenant_id)
    try:
        data = store.pack_agent(agent_id)
    except NotImplementedError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc

    AuditService(db).record(
        action="memory.package.export",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="导出记忆整包",
        detail={"bytes": len(data)},
    )
    db.commit()
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="agent-{agent_id}.hmpkg"'},
    )


@router.post("/agents/{agent_id}/memories/package", status_code=status.HTTP_200_OK)
async def import_memory_package(
    agent_id: str,
    request: Request,
    on_conflict: str = Query(default="skip", pattern="^(skip|replace|raise)$"),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    agent = get_or_404(db, Agent, agent_id, "Agent")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > settings.backup_max_bytes:
            raise AppError(ErrorCode.VALIDATION_ERROR, "记忆包超过大小上限", status_code=413)
        data.extend(chunk)
    if not data.startswith(b"PK"):
        raise AppError(ErrorCode.VALIDATION_ERROR, "不是有效的 .hmpkg 文件", status_code=422)

    store = LibraryStore(db, agent.tenant_id)
    try:
        summary = store.adopt_package(agent_id, bytes(data), on_conflict=on_conflict)
    except NotImplementedError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    except Exception as exc:  # noqa: BLE001 - 包损坏要变成 422，而不是 500
        logger.exception("memory package import failed")
        raise AppError(ErrorCode.VALIDATION_ERROR, "记忆包无法导入", status_code=422) from exc

    AuditService(db).record(
        action="memory.package.import",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="导入记忆整包",
        detail={"applied": summary.get("applied"), "skipped": summary.get("skipped")},
    )
    db.commit()
    return summary
