"""Agent 的发布与灰度（V0.4）。

**版本 ≠ 发布。** 版本是「配置改过哪些点」的存档，发布是「线上现在跑哪一版」的承诺。
没有发布这一层时，改完 Agent 立即全量生效，回滚只能人肉改回去——而且没法先给 5% 的流量试。

## 通道模型：stable / canary

刻意只做两条通道，不做任意权重表：

| 通道 | 含义 | 数量约束 |
|---|---|---|
| `stable` | 全量（隐式 100% - canary%） | 每个 Agent 至多一条 active |
| `canary` | 按 `traffic_percent` 抽流量 | 每个 Agent 至多一条 active |

任意权重表会让「稳定版是谁」变成需要计算的问题；两条通道让回滚永远是
「把 stable 指回上一版」这一个动作。

## 分流必须粘

按 **conversation_id 的稳定哈希** 分流：同一个会话永远落在同一条发布上。
否则同一段对话里模型会突然换人，上下文、工具行为、语气全部错乱——
这不是灰度，是随机故障。

## 快照必须自带

发布存的是**发布时刻的配置副本**，不是版本 id 的引用。版本行会被自动清理
（`MAX_AUTO_VERSIONS`），而线上行为不能因为一次清理就变。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, AgentRelease, AgentVersion, now_utc
from app.services.grounding.quality import enforce_release

CHANNEL_STABLE = "stable"
CHANNEL_CANARY = "canary"
CHANNELS = (CHANNEL_STABLE, CHANNEL_CANARY)

STATUS_ACTIVE = "active"
STATUS_ARCHIVED = "archived"

# canary 的百分比上限：100 等于「全量」，那就不是灰度了，应该走 promote。
MAX_CANARY_PERCENT = 99


@dataclass(frozen=True)
class EffectiveAgent:
    """运行时真正生效的 Agent 配置。

    刻意不是 ORM 对象：发布快照不能写回 `agents` 表——那会把一次灰度
    变成对线上配置的永久修改。这里只带运行时要用的字段。
    """

    id: str
    name: str
    description: str | None
    system_prompt: str
    model: str
    skill_names: tuple[str, ...]
    secret_names: tuple[str, ...]
    release_id: str | None = None


def effective_agent(agent: Agent, release: AgentRelease | None = None) -> EffectiveAgent:
    """把 Agent 与（可选的）发布快照合成运行时配置。

    Secret 授权永远取 **Agent 当前值**，不取发布快照：凭据授权与工具授权一样，
    不应该被一次回滚带回旧状态（少授权是故障，多授权是越权）。
    """
    snapshot: dict[str, Any] = dict(release.snapshot or {}) if release else {}
    return EffectiveAgent(
        id=agent.id,
        name=str(snapshot.get("name", agent.name)),
        description=snapshot.get("description", agent.description),
        system_prompt=str(snapshot.get("system_prompt", agent.system_prompt)),
        model=str(snapshot.get("model", agent.model)),
        skill_names=tuple(snapshot.get("skill_names", agent.skill_names or [])),
        secret_names=tuple(agent.secret_names or []),
        release_id=release.id if release else None,
    )


def bucket_of(conversation_id: str | None) -> int:
    """把会话 id 映射到 0..99。缺会话时用固定桶（无状态调用落到 stable 概率高）。"""
    key = conversation_id or "anonymous"
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % 100


def active_release(db: Session, agent_id: str, channel: str) -> AgentRelease | None:
    return db.scalars(
        select(AgentRelease)
        .where(
            AgentRelease.agent_id == agent_id,
            AgentRelease.channel == channel,
            AgentRelease.status == STATUS_ACTIVE,
        )
        .order_by(AgentRelease.created_at.desc())
        .limit(1)
    ).first()


def resolve_release(db: Session, agent_id: str, conversation_id: str | None) -> AgentRelease | None:
    """按灰度比例挑一条生效发布；没有发布时返回 None（走 Agent 当前配置）。"""
    stable = active_release(db, agent_id, CHANNEL_STABLE)
    canary = active_release(db, agent_id, CHANNEL_CANARY)
    if canary is not None and canary.traffic_percent > 0 and bucket_of(conversation_id) < canary.traffic_percent:
        return canary
    return stable or canary


def list_releases(db: Session, agent_id: str, *, include_archived: bool = False) -> list[AgentRelease]:
    query = select(AgentRelease).where(AgentRelease.agent_id == agent_id)
    if not include_archived:
        query = query.where(AgentRelease.status == STATUS_ACTIVE)
    return list(db.scalars(query.order_by(AgentRelease.created_at.desc())).all())


def get_release(db: Session, agent_id: str, release_id: str) -> AgentRelease | None:
    return db.scalars(
        select(AgentRelease).where(
            AgentRelease.id == release_id,
            AgentRelease.agent_id == agent_id,
        )
    ).first()


def _find_version(db: Session, agent_id: str, version_id: str) -> AgentVersion:
    version = db.scalars(
        select(AgentVersion).where(
            AgentVersion.id == version_id,
            AgentVersion.agent_id == agent_id,
        )
    ).first()
    if version is None:
        raise AppError(ErrorCode.NOT_FOUND, "版本不存在", status_code=404)
    return version


def publish(
    db: Session,
    agent: Agent,
    *,
    version_id: str,
    channel: str = CHANNEL_STABLE,
    traffic_percent: int = 0,
    label: str | None = None,
    actor: str | None = None,
) -> AgentRelease:
    """把某一版发到某条通道。

    - 首次发布必须是 `stable`：没有稳定版时，canary 的剩余流量无处可去；
    - 发新的 stable 会**归档旧 stable 和旧 canary**——稳定版换代时，
      旧灰度已经没有意义，留着只会让「线上到底几条通道」变得含混；
    - 发新的 canary 会归档旧 canary。
    """
    if channel not in CHANNELS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知通道 {channel}", status_code=422)

    version = _find_version(db, agent.id, version_id)
    enforce_release(db, agent.id, version_id)
    snapshot = dict(version.snapshot or {})

    current_stable = active_release(db, agent.id, CHANNEL_STABLE)
    if channel == CHANNEL_CANARY and current_stable is None:
        raise AppError(
            ErrorCode.CONFLICT,
            "还没有稳定发布：请先把某一版发布到 stable，再开灰度",
            status_code=409,
        )
    if not 0 <= traffic_percent <= MAX_CANARY_PERCENT:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"灰度比例必须在 0..{MAX_CANARY_PERCENT} 之间（100 请用 promote 转正）",
            status_code=422,
        )

    now = now_utc()
    if channel == CHANNEL_STABLE:
        for existing in (current_stable, active_release(db, agent.id, CHANNEL_CANARY)):
            if existing is not None:
                existing.status = STATUS_ARCHIVED
                existing.updated_at = now
        traffic_percent = 0
    else:
        existing = active_release(db, agent.id, CHANNEL_CANARY)
        if existing is not None:
            existing.status = STATUS_ARCHIVED
            existing.updated_at = now

    release = AgentRelease(
        agent_id=agent.id,
        version_id=version.id,
        version=version.version,
        channel=channel,
        traffic_percent=traffic_percent,
        status=STATUS_ACTIVE,
        label=label or version.label,
        snapshot=snapshot,
        published_by=actor,
        created_at=now,
        updated_at=now,
    )
    db.add(release)
    db.flush()
    return release


def set_traffic(db: Session, release: AgentRelease, percent: int) -> AgentRelease:
    """调灰度比例。stable 的比例是「剩下的那些」，不能直接设置。"""
    if release.status != STATUS_ACTIVE or release.channel != CHANNEL_CANARY:
        raise AppError(
            ErrorCode.CONFLICT,
            "只有生效中的灰度发布可以调流量",
            status_code=409,
        )
    if not 0 <= percent <= MAX_CANARY_PERCENT:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"灰度比例必须在 0..{MAX_CANARY_PERCENT} 之间",
            status_code=422,
        )
    if percent > release.traffic_percent:
        enforce_release(db, release.agent_id, release.version_id)
    release.traffic_percent = percent
    release.updated_at = now_utc()
    db.flush()
    return release


def promote(db: Session, release: AgentRelease) -> AgentRelease:
    """灰度转正：当前 canary 变成 stable，旧 stable 归档。"""
    if release.status != STATUS_ACTIVE or release.channel != CHANNEL_CANARY:
        raise AppError(ErrorCode.CONFLICT, "只有生效中的灰度发布可以转正", status_code=409)

    enforce_release(db, release.agent_id, release.version_id)
    now = now_utc()
    stable = active_release(db, release.agent_id, CHANNEL_STABLE)
    if stable is not None:
        stable.status = STATUS_ARCHIVED
        stable.updated_at = now
    release.channel = CHANNEL_STABLE
    release.traffic_percent = 0
    release.updated_at = now
    db.flush()
    return release


def archive(db: Session, release: AgentRelease) -> AgentRelease:
    """下线一条发布。归档 canary 等于「灰度撤回」，流量自然回到 stable。"""
    if release.status == STATUS_ARCHIVED:
        return release
    if release.channel == CHANNEL_STABLE:
        raise AppError(
            ErrorCode.CONFLICT,
            "稳定版不能下线：请改为发布另一个稳定版（或先开灰度再转正）",
            status_code=409,
        )
    release.status = STATUS_ARCHIVED
    release.updated_at = now_utc()
    db.flush()
    return release
