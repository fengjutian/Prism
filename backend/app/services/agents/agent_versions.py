"""Agent 的配置版本：存版、看历史、回滚。

**为什么要有版本**：Agent 的配置是原地覆盖的。改坏了回不去，也说不清
"上次还好好的，这次开始抽风，到底改了哪一项"。审计链能证明"改过"，
但不能让人**改回去**。

**快照的边界**（整个设计里最容易做错的地方）：快照里有的字段，回滚就会改；
快照里没有的字段，回滚一概不动。所以快照只装 Agent 自身的五个字段
（name / description / system_prompt / model / skill_names），**不含工具授权**——
工具授权是 policy_rules，回滚去动它会删掉别人后来新建的规则。
工具授权的版本化是另一件事，见 docs/features/agents/agent-versions.md §2.1。

**什么时候存版**：每次保存**之后**存一版。这样版本列表是一条完整的状态
序列，最后一版就是当前状态；如果是"改之前"存，列表里就没有当前状态，
回滚目标永远是"上一个"。

**回滚不产生新版本**：回滚是回到一个已有的点，不是产生一个新的点。
但回滚要写审计——审计记"发生了什么"，版本记"有哪些状态"，两者分工不同。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.entities import Agent, AgentVersion, now_utc

# 快照覆盖的字段。**只有这些字段**会被回滚改动。
SNAPSHOT_FIELDS = ("name", "description", "system_prompt", "model", "skill_names")

# 自动版本与手动版本各自的保留上限。
# 自动版本对应"每次保存"，量大但价值均匀；手动版本是用户有意留的里程碑，
# 价值更高，所以给更大的额度。
MAX_AUTO_VERSIONS = 50
MAX_MANUAL_VERSIONS = 100

SOURCE_AUTO = "auto"
SOURCE_MANUAL = "manual"


def snapshot_of(agent: Agent) -> dict[str, Any]:
    """当前配置的可存储快照。

    `skill_names` 要复制一份：直接存列表本身的话，之后原地修改会连快照
    一起改掉——那就不是快照了。
    """
    return {
        "name": agent.name,
        "description": agent.description,
        "system_prompt": agent.system_prompt,
        "model": agent.model,
        "skill_names": list(agent.skill_names or []),
    }


def changed_fields(previous: dict[str, Any] | None, current: dict[str, Any]) -> list[str]:
    """相对上一版改了哪些字段。

    `previous` 为 None 表示这是第一版——那时所有字段都算"改过"。
    """
    if previous is None:
        return list(SNAPSHOT_FIELDS)
    changed: list[str] = []
    for field in SNAPSHOT_FIELDS:
        if previous.get(field) != current.get(field):
            changed.append(field)
    return changed


def _latest(db: Session, agent_id: str) -> AgentVersion | None:
    return db.scalars(
        select(AgentVersion)
        .where(AgentVersion.agent_id == agent_id)
        .order_by(AgentVersion.version.desc())
        .limit(1)
    ).first()


def _prune(db: Session, agent_id: str, source: str, keep: int) -> None:
    """同源的版本超过上限时删最旧的。

    只删**最旧**的：最新的永远是当前状态，删它等于把"现在"弄丢。
    """
    if keep <= 0:
        return
    total = (
        db.scalar(
            select(func.count())
            .select_from(AgentVersion)
            .where(AgentVersion.agent_id == agent_id, AgentVersion.source == source)
        )
        or 0
    )
    if total <= keep:
        return
    stale = db.scalars(
        select(AgentVersion.id)
        .where(AgentVersion.agent_id == agent_id, AgentVersion.source == source)
        .order_by(AgentVersion.version.asc())
        .limit(total - keep)
    ).all()
    if stale:
        db.execute(delete(AgentVersion).where(AgentVersion.id.in_(stale)))


def create_version(
    db: Session,
    agent: Agent,
    *,
    source: str = SOURCE_AUTO,
    label: str | None = None,
    actor: str | None = None,
) -> AgentVersion:
    """给当前配置存一版。"""
    previous = _latest(db, agent.id)
    snapshot = snapshot_of(agent)
    changed = changed_fields(previous.snapshot if previous else None, snapshot)

    version = (previous.version + 1) if previous else 1
    item = AgentVersion(
        agent_id=agent.id,
        version=version,
        label=label,
        source=source,
        snapshot=snapshot,
        changed=changed,
        created_by=actor,
        created_at=now_utc(),
    )
    db.add(item)
    db.flush()

    _prune(
        db,
        agent.id,
        source,
        MAX_MANUAL_VERSIONS if source == SOURCE_MANUAL else MAX_AUTO_VERSIONS,
    )
    return item


def list_versions(db: Session, agent_id: str) -> list[AgentVersion]:
    """版本列表，按版本号降序（新的在前）。"""
    return list(
        db.scalars(
            select(AgentVersion)
            .where(AgentVersion.agent_id == agent_id)
            .order_by(AgentVersion.version.desc())
        ).all()
    )


def get_version(db: Session, agent_id: str, version_id: str) -> AgentVersion | None:
    """按 id 取某一版。**必须带 agent_id 条件**：否则能读到别的 Agent 的版本。"""
    return db.scalars(
        select(AgentVersion).where(
            AgentVersion.id == version_id,
            AgentVersion.agent_id == agent_id,
        )
    ).first()


def restore_version(agent: Agent, version: AgentVersion) -> list[str]:
    """把 Agent 恢复到某一版，返回**实际改了哪些字段**。

    只改快照里有的字段；快照里没有的一概不动（见模块文档的边界约定）。
    """
    snapshot = version.snapshot or {}
    changed: list[str] = []
    for field in SNAPSHOT_FIELDS:
        if field not in snapshot:
            continue
        value = snapshot[field]
        if field == "skill_names":
            value = list(value or [])
        if getattr(agent, field) != value:
            setattr(agent, field, value)
            changed.append(field)
    return changed
