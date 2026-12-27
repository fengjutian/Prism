"""Portable memory data scoped to one agent.

文件格式是产品自己的契约；数据落在独立记忆库里（``prism_memory``）。
导出只带 Agent 专属记忆，导入按「正文 + 标签」去重，级别取档案与租户默认的较严者。
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.models.entities import Agent
from app.services.governance import sensitivity
from app.services.memory_store.library import (
    ARCHIVE_FORMAT,
    ARCHIVE_VERSION,
    export_agent_memories,
    import_agent_memories,
)


class PortableMemory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    tags: list[str] = Field(default_factory=list)
    # 数据级别随档案走（V0.5）：导出再导入不该把 L3 记忆洗成 L1。
    # 旧档案没有这个字段，按 L1 解析；导入时再与租户默认级别取较严者。
    sensitivity: Literal["L1", "L2", "L3", "L4"] = "L1"


class MemoryArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["prism.agent-memories", "open-agent-os.agent-memories"]
    version: Literal[1]
    memories: list[PortableMemory]


class MemoryImportResult(BaseModel):
    created: int
    skipped: int


def _tenant_of(db: Session, agent_id: str) -> str:
    agent = db.get(Agent, agent_id)
    return agent.tenant_id if agent else ""


def export_memories(db: Session, agent_id: str) -> MemoryArchive:
    payload = export_agent_memories(db, _tenant_of(db, agent_id), agent_id)
    return MemoryArchive.model_validate(payload)


async def import_memories(db: Session, agent_id: str, archive: MemoryArchive) -> MemoryImportResult:
    created, skipped = await import_agent_memories(
        db,
        _tenant_of(db, agent_id),
        agent_id,
        archive.model_dump(),
    )
    return MemoryImportResult(created=created, skipped=skipped)


__all__ = [
    "ARCHIVE_FORMAT",
    "ARCHIVE_VERSION",
    "MemoryArchive",
    "MemoryImportResult",
    "PortableMemory",
    "export_memories",
    "import_memories",
    "sensitivity",
]
