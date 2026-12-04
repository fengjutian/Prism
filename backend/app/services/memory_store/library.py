"""宿主侧记忆适配层。

事实、证据、召回、分层都在 ``prism_memory``（独立包）里；本模块只做三件宿主才能做的事：

1. **选存储**：SQLite 一租户一个文件，或跟随 ``DATABASE_URL`` 用 PostgreSQL；
   命名空间把「租户级」和「Agent 级」分开，召回时合并成一次注入。
2. **挂治理**：库里的 ``AtomCard`` 不带密级、标签、来源会话，这些是本产品的字段，
   放在宿主自己的 ``memory_annotations`` 表里，以 atom_id 为主键。
3. **拼产品语义**：列表、检索、导出、强记忆候选。

边界：不在本模块里实现任何检索算法。搜索走库的 FTS5，排序走库的召回流水线，
这里只做「两次命名空间查询 + 去重 + 标注」。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import Agent, MemoryAnnotation
from app.services.governance import sensitivity
from prism_memory import Memory, MemoryService
from prism_memory.types import AtomCard

logger = logging.getLogger(__name__)

ARCHIVE_FORMAT = "open-agent-os.agent-memories"
ARCHIVE_VERSION = 1


@dataclass(frozen=True)
class MemoryItem:
    """一条记忆在 API 层的形状（与 ``MemoryRead`` 对齐）。"""

    id: str
    content: str
    agent_id: str | None
    tags: list[str] = field(default_factory=list)
    sensitivity: str = "L1"
    source_conversation_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


def _token(value: str) -> str:
    """把 UUID 变成合法的 SQL 标识符片段（命名空间会被拼进表名）。"""
    return "".join(char for char in value if char.isalnum())[:32]


def namespace_for(tenant_id: str, agent_id: str | None) -> str:
    base = f"t_{_token(tenant_id)}"
    return f"{base}_a_{_token(agent_id)}" if agent_id else base


def _sqlite_root() -> Path:
    if settings.memory_dir:
        return Path(settings.memory_dir)
    url = settings.database_url
    if url.startswith("sqlite:///"):
        database = Path(url.removeprefix("sqlite:///"))
        return database.parent / "memory"
    return Path("data/memory")


def _postgres_dsn() -> str:
    return settings.database_url.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+psycopg2://", "postgresql://"
    )


def backend_spec(tenant_id: str) -> tuple[str, dict[str, Any]]:
    """返回 ``(backend, backend_config)``；SQLite 一租户一个文件。"""
    configured = (settings.memory_backend or "").strip().lower()
    kind = configured or ("postgres" if settings.database_url.startswith("postgresql") else "sqlite")
    if kind == "postgres":
        return "postgres", {"dsn": _postgres_dsn()}
    root = _sqlite_root()
    root.mkdir(parents=True, exist_ok=True)
    return "sqlite", {"db_path": str(root / f"tenant-{_token(tenant_id)}.sqlite")}


@contextmanager
def open_memory(tenant_id: str, agent_id: str | None) -> Iterator[Memory]:
    """打开一个命名空间的连接；用完即关，不跨请求缓存（测试会换库路径）。"""
    kind, config = backend_spec(tenant_id)
    memory = Memory(namespace=namespace_for(tenant_id, agent_id), backend=kind, backend_config=config)
    try:
        yield memory
    finally:
        try:
            memory.backend.close()
        except Exception:  # noqa: BLE001 - 关闭失败不该盖住业务结果
            logger.debug("memory backend close failed", exc_info=True)


def _norm_level(value: str | None) -> str:
    return sensitivity.normalize_or(value, sensitivity.LOWEST)


def _as_utc(value: datetime | None) -> datetime:
    """库返回的时间可能是 naive（SQLite），统一成带时区的 UTC 再比较/序列化。"""
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class LibraryStore:
    """一个租户的记忆读写门面；``db`` 只用于标注表。"""

    def __init__(self, db: Session, tenant_id: str) -> None:
        self.db = db
        self.tenant_id = tenant_id

    # ------------------------------------------------------------------
    # 标注
    # ------------------------------------------------------------------

    def _annotations(self, atom_ids: list[str]) -> dict[str, MemoryAnnotation]:
        if not atom_ids:
            return {}
        rows = self.db.scalars(
            select(MemoryAnnotation).where(MemoryAnnotation.id.in_(atom_ids))
        ).all()
        return {row.id: row for row in rows}

    def _item(self, atom: AtomCard, agent_id: str | None) -> MemoryItem:
        annotation = self._annotations([atom.id]).get(atom.id)
        return MemoryItem(
            id=atom.id,
            content=atom.assertion,
            agent_id=annotation.agent_id if annotation else agent_id,
            tags=list(annotation.tags or []) if annotation else [],
            sensitivity=_norm_level(annotation.sensitivity if annotation else None),
            source_conversation_id=annotation.source_conversation_id if annotation else None,
            created_at=_as_utc(annotation.created_at if annotation else atom.created_at),
        )

    def _annotate(
        self,
        atom_id: str,
        *,
        agent_id: str | None,
        tags: list[str],
        level: str,
        source_conversation_id: str | None,
    ) -> None:
        self.db.add(
            MemoryAnnotation(
                id=atom_id,
                tenant_id=self.tenant_id,
                agent_id=agent_id,
                tags=list(tags),
                sensitivity=_norm_level(level),
                source_conversation_id=source_conversation_id,
            )
        )
        self.db.flush()

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------

    def save(
        self,
        content: str,
        *,
        agent_id: str | None = None,
        tags: list[str] | None = None,
        level: str | None = None,
        source_conversation_id: str | None = None,
    ) -> MemoryItem:
        tags = list(tags or [])
        with open_memory(self.tenant_id, agent_id) as memory:
            node = memory.store(
                content.strip(),
                topic=tags[0][:40] if tags else None,
                conversation_id=source_conversation_id,
            )
            atom_id = node.atom_id or node.id
            atom = memory.get_atom(atom_id)
        created_at = _as_utc(atom.created_at if atom else None)
        item = MemoryItem(
            id=atom_id,
            content=atom.assertion if atom else content.strip(),
            agent_id=agent_id,
            tags=tags,
            sensitivity=_norm_level(level),
            source_conversation_id=source_conversation_id,
            created_at=created_at,
        )
        self._annotate(
            atom_id,
            agent_id=agent_id,
            tags=tags,
            level=item.sensitivity,
            source_conversation_id=source_conversation_id,
        )
        return item

    def delete(self, atom_id: str) -> bool:
        annotation = self.db.get(MemoryAnnotation, atom_id)
        if annotation is None:
            return False
        with open_memory(self.tenant_id, annotation.agent_id) as memory:
            memory.deprecate_atom(atom_id, actor="user", note="deleted from memory page")
        self.db.delete(annotation)
        self.db.flush()
        return True

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------

    def _agent_ids(self) -> list[str]:
        return list(
            self.db.scalars(select(Agent.id).where(Agent.tenant_id == self.tenant_id)).all()
        )

    def _scopes(self, agent_id: str | None) -> list[str | None]:
        """召回/列表要覆盖的命名空间：Agent 级优先，再租户级。"""
        if agent_id:
            return [agent_id, None]
        return [*self._agent_ids(), None]

    def recall(self, query: str, *, agent_id: str | None, limit: int) -> list[MemoryItem]:
        """按查询召回；Agent 级在前、租户级在后，按断言去重。

        注入走库的 prompt 召回（``MemoryService.recall``）而不是 ``search_atoms``：
        后者是给「关键词检索」用的，整句自然语言（"我们用的主题是什么？"）不会命中；
        前者会做查询解析、打分与预算，这才是运行时该用的入口。
        """
        seen: set[str] = set()
        items: list[MemoryItem] = []
        for scope in self._scopes(agent_id):
            with open_memory(self.tenant_id, scope) as memory:
                result = MemoryService(memory).recall(query, limit=max(limit * 2, 8))
                snippets = [s for s in result.snippets if getattr(s, "layer", "atom") == "atom"]
                annotations = self._annotations([s.source_id for s in snippets])
                for snippet in snippets:
                    key = snippet.text.strip()
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    annotation = annotations.get(snippet.source_id)
                    items.append(
                        MemoryItem(
                            id=snippet.source_id,
                            content=key,
                            agent_id=annotation.agent_id if annotation else scope,
                            tags=list(annotation.tags or []) if annotation else [],
                            sensitivity=_norm_level(annotation.sensitivity if annotation else None),
                            source_conversation_id=(
                                annotation.source_conversation_id if annotation else None
                            ),
                            created_at=_as_utc(annotation.created_at if annotation else None),
                        )
                    )
                    if len(items) >= limit:
                        return items
        return items

    def list(
        self,
        *,
        agent_id: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[MemoryItem], int]:
        collected: list[MemoryItem] = []
        for scope in self._scopes(agent_id):
            with open_memory(self.tenant_id, scope) as memory:
                atoms = (
                    memory.search_atoms(query, limit=200)
                    if query
                    else memory.list_atoms(limit=200)
                )
            collected.extend(self._item(atom, scope) for atom in atoms)
        collected.sort(key=lambda item: item.created_at, reverse=True)
        return collected[offset : offset + limit], len(collected)

    def get(self, atom_id: str) -> MemoryItem | None:
        for scope in [*self._agent_ids(), None]:
            with open_memory(self.tenant_id, scope) as memory:
                atom = memory.get_atom(atom_id)
            if atom is not None:
                return self._item(atom, scope)
        return None

    def all_for_agent(self, agent_id: str) -> list[MemoryItem]:
        with open_memory(self.tenant_id, agent_id) as memory:
            atoms = memory.list_atoms(limit=1000)
        return [self._item(atom, agent_id) for atom in atoms]

    def review_candidates(self, agent_id: str, policy: dict[str, Any]) -> list[MemoryItem]:
        """强记忆候选：与人工资料词法重合、且来自会话的自动记忆。

        判定用宿主自己的分词/打分（``memory.py``），因为「该不该拦住」是产品规则，
        不是库的召回算法。
        """
        from app.services.memory_store.memory import MEMORY_REVIEW_THRESHOLD, score, tokens

        manual = tokens(str(policy.get("profile") or "") + "\n" + str(policy.get("instructions") or ""))
        if not manual:
            return []
        resolved = set(policy.get("reviewed_ids") or []) | set(policy.get("suppressed_ids") or [])
        items = [
            item
            for item in self.all_for_agent(agent_id)
            if item.source_conversation_id and item.id not in resolved
        ]
        return [item for item in items if score(manual, item.content) >= MEMORY_REVIEW_THRESHOLD]


def export_agent_memories(db: Session, tenant_id: str, agent_id: str) -> dict[str, Any]:
    store = LibraryStore(db, tenant_id)
    return {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        "memories": [
            {
                "content": item.content,
                "tags": item.tags,
                "sensitivity": item.sensitivity,
            }
            for item in store.all_for_agent(agent_id)
            if item.content.strip()
        ],
    }


def import_agent_memories(
    db: Session, tenant_id: str, agent_id: str, archive: dict[str, Any]
) -> tuple[int, int]:
    store = LibraryStore(db, tenant_id)
    existing = {(item.content.strip(), tuple(item.tags)) for item in store.all_for_agent(agent_id)}
    created = 0
    for raw in archive.get("memories") or []:
        content = str(raw.get("content") or "").strip()
        tags = [str(tag)[:40] for tag in raw.get("tags") or []][:10]
        if not content or (content, tuple(tags)) in existing:
            continue
        existing.add((content, tuple(tags)))
        store.save(
            content,
            agent_id=agent_id,
            tags=tags,
            level=sensitivity.max_level(
                str(raw.get("sensitivity") or sensitivity.LOWEST), sensitivity.default_level()
            ),
        )
        created += 1
    total = len(archive.get("memories") or [])
    return created, total - created
