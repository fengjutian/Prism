"""会话级设置的归一化与校验。

「模型覆盖」与「绑定知识库」这两条规则同时被新建会话
（`POST /agents/{id}/conversations`）与修改会话（`PATCH /conversations/{id}`）使用；
写在路由里会变成两份，改一处忘一处时界面显示的和实际生效的就不一致了。

绑定知识库要查库（租户归属），所以落在服务层——路由层不该有 `select`。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import KnowledgeBase
from app.schemas.dto import KnowledgeDocumentMetadata
from app.services.conversations.conversation_knowledge import MAX_BOUND_BASES


def normalize_conversation_model(raw: str | None) -> str | None:
    """会话级模型：空串视为「不覆盖」，交给 Agent（含发布快照）决定。"""
    value = (raw or "").strip()
    return value or None


def normalize_knowledge_filters(filters: KnowledgeDocumentMetadata) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for field, value in filters.model_dump().items():
        if isinstance(value, list):
            items = [str(item).strip() for item in value if str(item).strip()]
            if items:
                normalized[field] = items
            continue
        text = str(value).strip()
        if text:
            normalized[field] = text
    return normalized


def normalize_knowledge_base_ids(db: Session, values: list[str]) -> list[str]:
    """会话绑定的知识库：去重并校验租户归属。

    不存在的 id 直接 422，而不是静默丢掉——静默会让界面显示「已挂载」，
    但模型永远检索不到，排查成本比一次报错高得多。
    """
    normalized: list[str] = []
    for raw in values:
        value = str(raw).strip()
        if not value or value in normalized:
            continue
        # 用 select 而不是 db.get：租户过滤挂在 ORM 查询上，get 可能绕过它
        exists = db.scalar(select(KnowledgeBase.id).where(KnowledgeBase.id == value))
        if exists is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"知识库 {value} 不存在或不属于当前租户",
                status_code=422,
                details={"knowledge_base_id": value},
            )
        normalized.append(value)
    if len(normalized) > MAX_BOUND_BASES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"一个会话最多绑定 {MAX_BOUND_BASES} 个知识库",
            status_code=422,
        )
    return normalized
