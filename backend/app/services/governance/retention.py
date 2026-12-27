"""按数据类别的留存与清理（V0.5 P1 / FR-7）。

## 为什么这件事不能只靠"删的时候顺手删干净"

泄露往往不发生在数据"在用"的时候，而发生在它"应该已经没了"的时候：
一年前的会话还躺在库里、产物文件还在磁盘上、系统知识库里的索引文档还能被搜到。
留存策略要回答的是**到期自动消失**，而不是等人想起来删。

## 四条硬规则

1. **默认全关**：`days <= 0` 或 `enabled = False` 一律不清理。开通留存是一次
   显式动作，不能让一次升级把客户的历史数据扫掉。
2. **审计不参与**：审计是证据，它的保留期不能被"数据留存"顺手删掉——
   否则第一个被清掉的就是"谁删了什么"的记录。
3. **先审计后删除**：每批删除写一条 `data.delete`（按类别聚合，含数量与样例 id），
   记录在删除之前落库。
4. **每批有上限**：单次每个类别最多删 `RETENTION_BATCH_LIMIT` 条，避免一个
   长期没跑的租户在启动瞬间锁库几分钟。

## 清理范围

| 类别 | 判据 | 连带清理 |
|---|---|---|
| conversation | `updated_at` 早于截止 | 消息（ORM cascade）、会话版本 |
| artifact | `created_at` 早于截止 | 存储后端文件、产物索引文档 |
| document | `created_at` 早于截止 | 分块、向量桶、关键词索引、索引任务 |

派生的语义缓存不单独清：它按 TTL 自己过期，且缓存键包含级别与 Agent，
不会因为"源没了"就变成另一个来源的数据。

**长期记忆不在本表管辖**：记忆已改为可插拔的记忆后端（`memory_store/library.py`），
它不是一张能用 SQL 按时间扫掉的表。等记忆后端的存储形态稳定后，由那一层提供
自己的留存接口；在这里塞一个"扫不到东西的类别"只会让政策看起来生效了。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import set_tenant, tenant_id_var
from app.db.session import SessionLocal
from app.models.entities import (
    Conversation,
    KnowledgeDocument,
    NetworkEgressEvent,
    RetentionPolicy,
    Tenant,
    ToolArtifact,
    now_utc,
)
from app.services.artifacts.deletion import delete_conversation_artifacts
from app.services.artifacts.service import artifact_storage_key
from app.services.audit.service import AuditService
from app.services.knowledge_base.knowledge import delete_document
from app.services.storage.registry import get_storage_backend

logger = logging.getLogger(__name__)

# 可配置留存的数据类别。新增类别时必须同时实现清理逻辑，
# 否则政策会变成一张"写了但不生效"的表。
CLASSES: tuple[str, ...] = ("conversation", "artifact", "document")

LABELS: dict[str, str] = {
    "conversation": "会话与消息",
    "artifact": "工具产物",
    "document": "知识库文档",
}

ACTION_POLICY = "retention.policy.update"
ACTION_DELETE = "data.delete"


def _normalize_class(data_class: str) -> str:
    if data_class not in CLASSES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"未知的数据类别 {data_class!r}（可选：{' / '.join(CLASSES)}）",
            status_code=422,
        )
    return data_class


# ---------------------------------------------------------------------------
# 策略读写
# ---------------------------------------------------------------------------


def list_policies(db: Session) -> list[RetentionPolicy]:
    return list(db.scalars(select(RetentionPolicy).order_by(RetentionPolicy.data_class)).all())


def effective_policies(db: Session) -> dict[str, dict[str, Any]]:
    """每个类别的生效策略；没有配置行的类别按「关闭」返回，而不是缺省键。"""
    rows = {row.data_class: row for row in list_policies(db)}
    return {
        data_class: {
            "data_class": data_class,
            "label": LABELS[data_class],
            "days": int(rows[data_class].days) if data_class in rows else 0,
            "enabled": bool(rows[data_class].enabled) if data_class in rows else False,
            "updated_at": rows[data_class].updated_at if data_class in rows else None,
        }
        for data_class in CLASSES
    }


def upsert_policy(db: Session, *, data_class: str, days: int, enabled: bool, actor: str) -> RetentionPolicy:
    """写入或覆盖一个类别的留存策略。`days` 允许 0（等于不清理）。"""
    data_class = _normalize_class(data_class)
    if days < 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "留存天数不能为负", status_code=422)
    # 上限 10 年：再长就不是"留存策略"，是"永不删除"，应该显式关闭而不是填一个天文数字。
    if days > 3650:
        raise AppError(ErrorCode.VALIDATION_ERROR, "留存天数不能超过 3650 天", status_code=422)

    row = db.scalar(select(RetentionPolicy).where(RetentionPolicy.data_class == data_class))
    if row is None:
        row = RetentionPolicy(data_class=data_class, days=days, enabled=enabled)
        db.add(row)
    else:
        row.days = days
        row.enabled = enabled

    AuditService(db).record(
        action=ACTION_POLICY,
        actor=actor,
        resource=f"retention:{data_class}",
        decision="allow",
        reason="更新数据留存策略",
        detail={"data_class": data_class, "days": days, "enabled": enabled},
    )
    db.commit()
    db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# 清理
# ---------------------------------------------------------------------------


def _audit_batch(db: Session, data_class: str, ids: list[str], cutoff: datetime) -> None:
    """一批删除写一条审计。样例 id 只留前 50 个，避免 detail 无限膨胀。"""
    AuditService(db).record(
        action=ACTION_DELETE,
        actor="system:retention",
        resource=f"retention:{data_class}",
        decision="allow",
        reason="留存到期清理",
        detail={
            "data_class": data_class,
            "count": len(ids),
            "cutoff": cutoff.isoformat(),
            "ids": ids[:50],
        },
    )


def _delete_artifacts(db: Session, cutoff: datetime, limit: int) -> list[str]:
    rows = list(
        db.scalars(
            select(ToolArtifact)
            .where(ToolArtifact.created_at < cutoff)
            .order_by(ToolArtifact.created_at)
            .limit(limit)
        ).all()
    )
    if not rows:
        return []
    backend = get_storage_backend()
    deleted: list[str] = []
    for artifact in rows:
        # 先删索引文档：它让正文可被检索，留着等于"删了文件但内容还在"。
        for document in db.scalars(
            select(KnowledgeDocument).where(KnowledgeDocument.source == f"artifact:{artifact.id}")
        ).all():
            delete_document(db, document)
        try:
            key = artifact_storage_key(artifact)
            if key is not None:
                backend.delete(key)
        except Exception:
            logger.warning(
                "retention artifact blob delete failed",
                extra={"fields": {"artifact_id": artifact.id}},
            )
        db.delete(artifact)
        deleted.append(artifact.id)
    return deleted


def _delete_documents(db: Session, cutoff: datetime, limit: int) -> list[str]:
    rows = list(
        db.scalars(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.created_at < cutoff)
            .order_by(KnowledgeDocument.created_at)
            .limit(limit)
        ).all()
    )
    deleted: list[str] = []
    for document in rows:
        delete_document(db, document)
        deleted.append(document.id)
    return deleted


def purge_expired_network_events(db: Session, *, now: datetime | None = None) -> int:
    """按独立设置清理过期的派生网络事件；审计日志不在清理范围内。"""
    days = int(settings.network_event_retention_days or 0)
    if days <= 0:
        return 0
    moment = now or now_utc()
    cutoff = moment - timedelta(days=days)
    rows = list(
        db.scalars(
            select(NetworkEgressEvent)
            .where(NetworkEgressEvent.created_at < cutoff)
            .order_by(NetworkEgressEvent.created_at)
            .limit(max(1, settings.retention_batch_limit))
        ).all()
    )
    deleted = [row.id for row in rows]
    for row in rows:
        db.delete(row)
    if deleted:
        _audit_batch(db, "network_event", deleted, cutoff)
    return len(deleted)


def purge_tenant(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """清一次当前租户的到期数据，返回各类别的删除条数。

    调用方负责租户上下文与事务提交（后台循环逐租户调用）。
    """
    moment = now or now_utc()
    limit = max(1, settings.retention_batch_limit)
    policies = effective_policies(db)
    counts: dict[str, int] = {}

    for data_class, policy in policies.items():
        days = int(policy["days"])
        if not policy["enabled"] or days <= 0:
            continue
        cutoff = moment - timedelta(days=days)

        if data_class == "conversation":
            rows = list(
                db.scalars(
                    select(Conversation)
                    .where(Conversation.updated_at < cutoff)
                    .order_by(Conversation.updated_at)
                    .limit(limit)
                ).all()
            )
            delete_conversation_artifacts(db, [row.id for row in rows])
            for conversation in rows:
                db.delete(conversation)
            deleted = [row.id for row in rows]
        elif data_class == "artifact":
            deleted = _delete_artifacts(db, cutoff, limit)
        else:  # document
            deleted = _delete_documents(db, cutoff, limit)

        if deleted:
            _audit_batch(db, data_class, deleted, cutoff)
            counts[data_class] = len(deleted)
            logger.info(
                "retention purged",
                extra={"fields": {"data_class": data_class, "count": len(deleted)}},
            )
    return counts


# ---------------------------------------------------------------------------
# 后台循环
# ---------------------------------------------------------------------------


async def retention_loop() -> None:
    """由 lifespan 启动；与备份调度同一形态：一轮失败不影响下一轮。"""
    logger.info(
        "retention sweep started",
        extra={"fields": {"tick_seconds": settings.retention_sweep_tick_seconds}},
    )
    while True:
        try:
            with _session() as db:
                tenant_ids = list(db.scalars(select(Tenant.id)).all())
            for tenant_id in tenant_ids:
                token = set_tenant(tenant_id)
                try:
                    with _session() as db:
                        counts = purge_tenant(db) if settings.retention_sweep_enabled else {}
                        network_deleted = purge_expired_network_events(db)
                        if network_deleted:
                            counts["network_event"] = network_deleted
                        db.commit()
                        if counts:
                            logger.info(
                                "retention sweep tenant done",
                                extra={"fields": {"tenant_id": tenant_id, **counts}},
                            )
                except Exception:
                    logger.exception(
                        "retention sweep tenant failed",
                        extra={"fields": {"tenant_id": tenant_id}},
                    )
                finally:
                    tenant_id_var.reset(token)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("retention tick failed")
        await asyncio.sleep(max(5.0, settings.retention_sweep_tick_seconds))


def _session():
    """延迟导入会话工厂：core 层不反向依赖 db 模块的导入顺序。"""
    return SessionLocal()
