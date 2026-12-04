"""Portable memory data scoped to one agent."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Memory
from app.services.governance import sensitivity


class PortableMemory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    tags: list[str] = Field(default_factory=list)
    # 数据级别随档案走（V0.5）：导出再导入不该把 L3 记忆洗成 L1。
    # 旧档案没有这个字段，按 L1 解析；导入时再与租户默认级别取较严者。
    sensitivity: Literal["L1", "L2", "L3", "L4"] = "L1"


class MemoryArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["open-agent-os.agent-memories"]
    version: Literal[1]
    memories: list[PortableMemory]


class MemoryImportResult(BaseModel):
    created: int
    skipped: int


def _agent_memories(db: Session, agent_id: str):
    return db.scalars(
        select(Memory).where(Memory.agent_id == agent_id).order_by(Memory.created_at, Memory.id)
    )


def export_memories(db: Session, agent_id: str) -> MemoryArchive:
    return MemoryArchive(
        format="open-agent-os.agent-memories",
        version=1,
        memories=[
            PortableMemory(
                content=item.content,
                tags=item.tags or [],
                sensitivity=sensitivity.normalize_or(item.sensitivity, sensitivity.LOWEST),
            )
            for item in _agent_memories(db, agent_id)
            if item.content.strip()
        ],
    )


def import_memories(db: Session, agent_id: str, archive: MemoryArchive) -> MemoryImportResult:
    seen = {(item.content.strip(), tuple(item.tags or [])) for item in _agent_memories(db, agent_id)}
    created = 0
    for item in archive.memories:
        key = (item.content, tuple(item.tags))
        if key in seen:
            continue
        seen.add(key)
        db.add(Memory(
            agent_id=agent_id,
            content=item.content,
            tags=item.tags,
            # 导入的级别不低于租户默认：外部档案标 L1 不代表内容就是公开的。
            sensitivity=sensitivity.max_level(item.sensitivity, sensitivity.default_level()),
        ))
        created += 1
    return MemoryImportResult(created=created, skipped=len(archive.memories) - created)
