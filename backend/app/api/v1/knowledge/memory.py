"""长期记忆：增删查、强记忆审阅、按需提炼。

事实与召回在独立包 ``prism_memory``；本层负责 HTTP、权限、审计与产品字段
（密级 / 标签 / 来源会话）。存储适配见 ``app.services.memory_store.library``。
"""

from __future__ import annotations

import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, Message
from app.schemas.dto import (
    ErrorEnvelope,
    MemoryConsolidateRequest,
    MemoryCreate,
    MemoryDetailRead,
    MemoryRead,
    Page,
)
from app.services.audit.service import AuditService
from app.services.governance import abac, sensitivity
from app.services.memory_store.library import LibraryStore, MemoryItem
from app.services.memory_store.memory import distill_conversation
from app.services.memory_store.memory_portability import (
    MemoryArchive,
    MemoryImportResult,
    export_memories,
    import_memories,
)
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import get_model_provider
from app.services.usage_reporting.quota import QuotaScope

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    502: {"model": ErrorEnvelope, "description": "模型调用失败"},
}

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["memory"], dependencies=[Depends(get_principal)])


class MemoryPolicyUpdate(BaseModel):
    profile: str = Field(default="", max_length=4000)
    instructions: str = Field(default="", max_length=4000)
    suppressed_ids: list[str] = Field(default_factory=list, max_length=200)
    reviewed_ids: list[str] = Field(default_factory=list, max_length=200)


def _read(item: MemoryItem) -> MemoryRead:
    return MemoryRead(
        id=item.id,
        agent_id=item.agent_id,
        content=item.content,
        tags=item.tags,
        source_conversation_id=item.source_conversation_id,
        sensitivity=sensitivity.normalize_or(item.sensitivity, sensitivity.LOWEST),  # type: ignore[arg-type]
        created_at=item.created_at,
        updated_at=item.created_at,
    )


@router.get("/agents/{agent_id}/memory-policy")
def read_memory_policy(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    policy = MemoryPolicyUpdate.model_validate(agent.memory_policy or {})
    store = LibraryStore(db, agent.tenant_id)
    candidates = store.review_candidates(agent_id, policy.model_dump())
    decided_ids = list(dict.fromkeys(policy.suppressed_ids + policy.reviewed_ids))
    decided = [item for item in (store.get(memory_id) for memory_id in decided_ids) if item]
    return {
        "policy": policy,
        "pending": [_read(item) for item in candidates],
        "decided": [_read(item) for item in decided],
    }


@router.put("/agents/{agent_id}/memory-policy")
def update_memory_policy(
    agent_id: str,
    payload: MemoryPolicyUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    agent.memory_policy = payload.model_dump()
    AuditService(db).record(
        action="memory.policy.update",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="Updated memory policy",
        detail={"suppressed_count": len(payload.suppressed_ids), "reviewed_count": len(payload.reviewed_ids)},
    )
    db.commit()
    return payload


def _archive_size_error() -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, "记忆迁移文件超过大小上限", status_code=413)


@router.get("/agents/{agent_id}/memories/export", responses=_ERRORS)
def export_agent_memories(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    # 记忆会进入后续 prompt，导出等于把该 Agent 的历史摊开给人看：
    # 与 memory-policy 一样走资源级授权，不能只靠租户隔离。
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    archive = export_memories(db, agent.id)
    data = archive.model_dump_json().encode("utf-8")
    if len(data) > settings.backup_max_bytes:
        raise _archive_size_error()
    AuditService(db).record(
        action="memory.export",
        actor=principal_actor(principal),
        resource=f"agent:{agent.id}",
        decision="allow",
        reason="导出 Agent 记忆",
        detail={"count": len(archive.memories)},
    )
    db.commit()
    return Response(
        data,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="agent-memories.json"'},
    )


@router.post("/agents/{agent_id}/memories/import", response_model=MemoryImportResult, responses=_ERRORS)
async def import_agent_memories(
    agent_id: str,
    request: Request,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    # 导入会改写这个 Agent 的长期记忆（后续注入 prompt），必须按写权限判定。
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > settings.backup_max_bytes:
            raise _archive_size_error()
        data.extend(chunk)
    try:
        archive = MemoryArchive.model_validate_json(data)
    except ValidationError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "不支持的记忆迁移文件或版本", status_code=422) from exc

    result = await import_memories(db, agent.id, archive)
    AuditService(db).record(
        action="memory.import",
        actor=principal_actor(principal),
        resource=f"agent:{agent.id}",
        decision="allow",
        reason="导入 Agent 记忆",
        detail=result.model_dump(),
    )
    db.commit()
    return result


@router.post("/memories", response_model=MemoryRead, status_code=status.HTTP_201_CREATED, responses=_ERRORS)
async def create_memory(
    payload: MemoryCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    if payload.agent_id is not None:
        get_or_404(db, Agent, payload.agent_id, "Agent")

    store = LibraryStore(db, principal.tenant_id)
    try:
        item = await store.asave(
            payload.content,
            agent_id=payload.agent_id,
            tags=payload.tags,
            # 显式指定优先，否则按租户默认级别。记忆会被注入后续上下文，
            # 不能因为「人工新增」就默认当成公开数据。
            level=(
                sensitivity.normalize(payload.sensitivity) if payload.sensitivity else sensitivity.default_level()
            ),
            source_conversation_id=payload.source_conversation_id,
        )
    except AppError as exc:
        if exc.code == ErrorCode.GUARDRAIL_BLOCKED:
            db.commit()
        raise
    AuditService(db).record(
        action="memory.create",
        actor=principal_actor(principal),
        resource=f"memory:{item.id}",
        decision="allow",
        reason="写入长期记忆",
        detail={"agent_id": item.agent_id, "tags": item.tags},
    )
    db.commit()
    return _read(item)


@router.get("/memories", response_model=Page[MemoryRead], responses=_ERRORS)
def list_memories(
    q: str | None = Query(default=None, max_length=200),
    agent_id: str | None = Query(default=None),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出记忆。`q` 走库的全文索引（FTS5），不是 `LIKE`。"""
    if agent_id:
        get_or_404(db, Agent, agent_id, "Agent")
    store = LibraryStore(db, principal.tenant_id)
    items, total = store.list_memories(agent_id=agent_id, query=q, limit=limit, offset=offset)
    return Page[MemoryRead](items=[_read(item) for item in items], total=total, limit=limit, offset=offset)


@router.get("/memories/{memory_id}/detail", response_model=MemoryDetailRead, responses=_ERRORS)
def memory_detail(
    memory_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """记忆的完整证据链：断言 + 原话 + 来源事件 + 标注。"""
    detail = LibraryStore(db, principal.tenant_id).detail(memory_id)
    if detail is None:
        raise AppError(ErrorCode.NOT_FOUND, "Memory not found", status_code=404)
    return detail


@router.get("/memories/{memory_id}", response_model=MemoryRead, responses=_ERRORS)
def get_memory(
    memory_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    store = LibraryStore(db, principal.tenant_id)
    item = store.get(memory_id)
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, "Memory not found", status_code=404)
    return _read(item)


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS)
def delete_memory(
    memory_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    store = LibraryStore(db, principal.tenant_id)
    item = store.get(memory_id)
    if item is None or not store.delete(memory_id):
        raise AppError(ErrorCode.NOT_FOUND, "Memory not found", status_code=404)
    AuditService(db).record(
        action="memory.delete",
        actor=principal_actor(principal),
        resource=f"memory:{memory_id}",
        decision="allow",
        reason="删除长期记忆",
        detail={"agent_id": item.agent_id},
    )
    db.commit()
    return None


@router.post("/memories/consolidate", responses=_ERRORS)
def consolidate_memories(
    payload: MemoryConsolidateRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """去重压缩：同实体高相似记忆合并，差的标记为 superseded。默认 dry-run。"""
    if payload.agent_id is not None:
        get_or_404(db, Agent, payload.agent_id, "Agent")
    result = LibraryStore(db, principal.tenant_id).consolidate(agent_id=payload.agent_id, dry_run=payload.dry_run)
    AuditService(db).record(
        action="memory.consolidate",
        actor=principal_actor(principal),
        resource="memory:consolidate",
        decision="allow",
        reason="合并重复记忆",
        detail={"agent_id": payload.agent_id, "dry_run": payload.dry_run, **result},
    )
    db.commit()
    return result


@router.post(
    "/conversations/{conversation_id}/memories/distill",
    response_model=list[MemoryRead],
    responses=_ERRORS,
)
async def distill(
    conversation_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """把一段会话提炼成长期记忆。显式触发，不自动跑——避免每轮多一次模型调用。"""
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
    agent = db.get(Agent, conversation.agent_id)
    if agent is None:
        raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)

    messages = db.scalars(
        select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at).limit(60)
    ).all()
    if len(messages) < 2:
        raise AppError(ErrorCode.VALIDATION_ERROR, "会话内容太少，无法提炼", status_code=422)

    transcript = "\n".join(f"{item.role}：{item.content}" for item in messages)
    # 提炼也是一次模型调用，必须走网关：
    # 否则它就是一条绕过配额的暗路（既不产生 Run，也不在用量报表里）。
    # 它没有 Run，所以用一次性的 run_id；网关会在调用结束时立即结算。
    gateway = Gateway(
        scope=QuotaScope(
            key_id=principal.key_id,
            user_id=principal.user_id,
            agent_id=agent.id,
            tenant_id=principal.tenant_id,
        ),
        run_id=f"distill_{uuid4().hex}",
        default_provider_factory=lambda: get_model_provider(),
        db=db,
    )
    try:
        extracted = await distill_conversation(
            gateway,
            model=conversation.model or agent.model,
            transcript=transcript,
            limit=settings.memory_distill_limit,
        )
    except AppError as exc:
        logger.warning("memory distill rejected: code=%s status=%s", exc.code, exc.status_code)
        raise
    except Exception as exc:
        logger.exception("memory distill failed")
        raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "提炼记忆失败", status_code=502) from exc

    store = LibraryStore(db, principal.tenant_id)
    created: list[MemoryItem] = []
    for item in extracted:
        try:
            created.append(
                await store.asave(
                    item["content"],
                    agent_id=conversation.agent_id,
                    tags=item.get("tags") or [],
                    # 从会话提炼出来的记忆继承会话级别：源数据是 L3，提炼结果不会自动变成 L1。
                    level=conversation.sensitivity,
                    source_conversation_id=conversation.id,
                )
            )
        except AppError as exc:
            if exc.code != ErrorCode.GUARDRAIL_BLOCKED:
                raise

    AuditService(db).record(
        action="memory.distill",
        actor=principal_actor(principal),
        resource=f"conversation:{conversation.id}",
        decision="allow",
        reason="从会话提炼记忆",
        detail={"created": len(created)},
    )
    db.commit()
    return [_read(item) for item in created]
