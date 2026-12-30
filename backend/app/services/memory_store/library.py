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
from functools import partial
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast

from prism_memory import Memory, MemoryService
from prism_memory.operations.migration.portable import SourceInfo, adopt, pack
from prism_memory.pipeline.lifecycle.consolidate import run_consolidation
from prism_memory.types import AtomCard
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import Agent, MemoryAnnotation
from app.services.governance import guardrails, sensitivity
from app.services.grounding.authority import blocked_sessions
from app.services.memory_store.llm import GatewayLLMClient
from app.services.memory_store.vector_index import backfill_memory_vectors, build_memory_vector

_load_memory = partial(import_module, "app.services.memory_store.memory")

logger = logging.getLogger(__name__)

ARCHIVE_FORMAT = "prism.agent-memories"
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


@dataclass(frozen=True)
class CandidateItem:
    """一条提炼候选（L1）在 API 层的形状。"""

    id: str
    title: str
    assertion: str
    quote: str
    status: str
    confidence: str
    importance: str
    subject: str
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


def _memory_vector(tenant_id: str, namespace: str):
    if not getattr(settings, "memory_vector_enabled", False):
        return None, None
    built = build_memory_vector(tenant_id=tenant_id, namespace=namespace)
    return built if built is not None else (None, None)


@contextmanager
def open_memory(tenant_id: str, agent_id: str | None) -> Iterator[Memory]:
    """打开一个命名空间的连接；用完即关，不跨请求缓存（测试会换库路径）。"""
    kind, config = backend_spec(tenant_id)
    namespace = namespace_for(tenant_id, agent_id)
    vector_index, embedding_provider = _memory_vector(tenant_id, namespace)
    memory = Memory(
        namespace=namespace,
        backend=kind,
        backend_config=config,
        vector_index=vector_index,
        embedding_provider=embedding_provider,
    )
    try:
        yield memory
    finally:
        try:
            # 上游 MemoryBackend 协议没声明 close()，但 sqlite/postgres 后端都实现了；
            # prism_memory 是 vendored 包（只允许机械改名），不能在这里补协议，
            # 所以就地收窄一次。
            cast(Any, memory.backend).close()
        except Exception:
            logger.debug("memory backend close failed", exc_info=True)


def _norm_level(value: str | None) -> str:
    return sensitivity.normalize_or(value, sensitivity.LOWEST)


def _as_utc(value: datetime | None) -> datetime:
    """库返回的时间可能是 naive（SQLite），统一成带时区的 UTC 再比较/序列化。"""
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def capture_turn(
    *,
    tenant_id: str,
    agent_id: str | None,
    session_id: str,
    user: str,
    assistant: str,
) -> bool:
    """把一轮对话写成 L0 证据；失败只记日志，绝不影响回复。"""
    if not (user or assistant):
        return False
    try:
        with open_memory(tenant_id, agent_id) as memory:
            MemoryService(memory).capture_turn(user=user, assistant=assistant, session_id=session_id)
    except Exception:
        logger.warning("memory capture failed", exc_info=True)
        return False
    return True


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
        rows = self.db.scalars(select(MemoryAnnotation).where(MemoryAnnotation.id.in_(atom_ids))).all()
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
        created_at: datetime | None = None,
    ) -> None:
        annotation = MemoryAnnotation(
            id=atom_id,
            tenant_id=self.tenant_id,
            agent_id=agent_id,
            tags=list(tags),
            sensitivity=_norm_level(level),
            source_conversation_id=source_conversation_id,
        )
        # 迁移场景要保留旧记忆的原始时间；不给就走列默认值（写入当下）。
        if created_at is not None:
            annotation.created_at = _as_utc(created_at)
        self.db.add(annotation)
        self.db.flush()

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------

    def _save(
        self,
        content: str,
        *,
        agent_id: str | None,
        tags: list[str],
        level: str | None,
        source_conversation_id: str | None,
        created_at: datetime | None = None,
    ) -> MemoryItem:
        with open_memory(self.tenant_id, agent_id) as memory:
            node = memory.store(
                content.strip(),
                topic=tags[0][:40] if tags else None,
                conversation_id=source_conversation_id,
            )
            atom_id = node.atom_id or node.id
            atom = memory.get_atom(atom_id)
        stamp = _as_utc(created_at) if created_at is not None else _as_utc(atom.created_at if atom else None)
        item = MemoryItem(
            id=atom_id,
            content=atom.assertion if atom else content.strip(),
            agent_id=agent_id,
            tags=tags,
            sensitivity=_norm_level(level),
            source_conversation_id=source_conversation_id,
            created_at=stamp,
        )
        self._annotate(
            atom_id,
            agent_id=agent_id,
            tags=tags,
            level=item.sensitivity,
            source_conversation_id=source_conversation_id,
            created_at=created_at,
        )
        return item

    def save(
        self,
        content: str,
        *,
        agent_id: str | None = None,
        tags: list[str] | None = None,
        level: str | None = None,
        source_conversation_id: str | None = None,
        created_at: datetime | None = None,
    ) -> MemoryItem:
        tags = list(tags or [])
        guardrails.check_memory_write(self.db, "\n".join([content, *tags]), level)
        return self._save(
            content,
            agent_id=agent_id,
            tags=tags,
            level=level,
            source_conversation_id=source_conversation_id,
            created_at=created_at,
        )

    async def asave(
        self,
        content: str,
        *,
        agent_id: str | None = None,
        tags: list[str] | None = None,
        level: str | None = None,
        source_conversation_id: str | None = None,
        created_at: datetime | None = None,
    ) -> MemoryItem:
        tags = list(tags or [])
        await guardrails.acheck_memory_write(self.db, "\n".join([content, *tags]), level)
        return self._save(
            content,
            agent_id=agent_id,
            tags=tags,
            level=level,
            source_conversation_id=source_conversation_id,
            created_at=created_at,
        )

    def adopt(
        self,
        atom_id: str,
        *,
        agent_id: str | None = None,
        tags: list[str] | None = None,
        level: str | None = None,
        source_conversation_id: str | None = None,
        created_at: datetime | None = None,
    ) -> MemoryItem:
        """给记忆库里**已存在**的 atom 补宿主标注。

        迁移崩在半路时会出现这种半成品：事实（atom）已经写进记忆库，
        但主库事务没提交，宿主字段（密级 / 标签 / 归属 / 来源会话）没写上。
        这里只补标注，不重复写 atom——否则重跑会写出第二份同样的记忆。
        """
        tags = list(tags or [])
        normalized = _norm_level(level)
        if self.db.get(MemoryAnnotation, atom_id) is None:
            self._annotate(
                atom_id,
                agent_id=agent_id,
                tags=tags,
                level=normalized,
                source_conversation_id=source_conversation_id,
                created_at=created_at,
            )
        with open_memory(self.tenant_id, agent_id) as memory:
            atom = memory.get_atom(atom_id)
        return MemoryItem(
            id=atom_id,
            content=atom.assertion if atom else "",
            agent_id=agent_id,
            tags=tags,
            sensitivity=normalized,
            source_conversation_id=source_conversation_id,
            created_at=_as_utc(created_at)
            if created_at is not None
            else _as_utc(atom.created_at if atom else None),
        )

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
        return list(self.db.scalars(select(Agent.id).where(Agent.tenant_id == self.tenant_id)).all())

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
                provenance: dict[str, set[str]] = {}
                for snippet in snippets:
                    annotation = annotations.get(snippet.source_id)
                    sessions = set()
                    if annotation and annotation.source_conversation_id:
                        sessions.add(annotation.source_conversation_id)
                    atom = memory.get_atom(snippet.source_id)
                    if atom and atom.raw_event_ids:
                        events = memory.get_raw_events_by_ids(list(atom.raw_event_ids))
                        sessions.update(e.session_id for e in events if e.session_id)
                    provenance[snippet.source_id] = sessions
                excluded = blocked_sessions(self.db, agent_id, set().union(*provenance.values()))
                for snippet in snippets:
                    if excluded.intersection(provenance[snippet.source_id]):
                        continue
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
                            source_conversation_id=(annotation.source_conversation_id if annotation else None),
                            created_at=_as_utc(annotation.created_at if annotation else None),
                        )
                    )
                    if len(items) >= limit:
                        return items
        return items

    def list_memories(
        self,
        *,
        agent_id: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
        shared_only: bool = False,
        include_shared: bool = False,
    ) -> tuple[list[MemoryItem], int]:
        collected: list[MemoryItem] = []
        scopes: list[str | None]
        if shared_only:
            scopes = [None]
        elif agent_id:
            scopes = [agent_id, None] if include_shared else [agent_id]
        else:
            scopes = self._scopes(None)
        for scope in scopes:
            with open_memory(self.tenant_id, scope) as memory:
                atoms = memory.search_atoms(query, limit=200) if query else memory.list_atoms(limit=200)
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

    def detail(self, atom_id: str, *, shared_only: bool = False) -> dict[str, Any] | None:
        """一条记忆的完整证据链：断言、原话、来源事件、标注。"""
        for scope in [None] if shared_only else self._scopes(None):
            with open_memory(self.tenant_id, scope) as memory:
                atom = memory.get_atom(atom_id)
                if atom is None:
                    continue
                events = memory.get_raw_events_by_ids(list(atom.raw_event_ids or []))
            item = self._item(atom, scope)
            return {
                "id": atom.id,
                "content": atom.assertion,
                "quote": atom.verbatim_quote,
                "confidence": atom.confidence,
                "importance": atom.importance,
                "occurred_at": _as_utc(atom.occurred_at),
                "created_at": item.created_at,
                "agent_id": item.agent_id,
                "tags": list(item.tags),
                "sensitivity": item.sensitivity,
                "source_conversation_id": item.source_conversation_id,
                "evidence": [
                    {
                        "id": event.id,
                        "content": event.content,
                        "event_type": event.event_type,
                        "timestamp": _as_utc(event.timestamp),
                    }
                    for event in events
                ],
            }
        return None

    def all_for_agent(self, agent_id: str) -> list[MemoryItem]:
        with open_memory(self.tenant_id, agent_id) as memory:
            atoms = memory.list_atoms(limit=1000)
        return [self._item(atom, agent_id) for atom in atoms]

    def consolidate(self, *, agent_id: str | None = None, dry_run: bool = True) -> dict[str, Any]:
        """去重压缩：同实体高相似原子合并，较差的标记为 superseded。

        默认只跑规则判定（高 Jaccard），不调用模型；LLM 灰区确认留给上游 CLI。
        """
        totals = {
            "dry_run": dry_run,
            "entities_scanned": 0,
            "duplicate_clusters_found": 0,
            "atoms_deprecated": 0,
            "llm_calls": 0,
            "journal_rows_added": 0,
        }
        for scope in self._scopes(agent_id):
            with open_memory(self.tenant_id, scope) as memory:
                stats = run_consolidation(memory, dry_run=dry_run)
            totals["entities_scanned"] += stats.entities_scanned
            totals["duplicate_clusters_found"] += stats.duplicate_clusters_found
            totals["atoms_deprecated"] += stats.atoms_deprecated
            totals["llm_calls"] += stats.llm_calls
            totals["journal_rows_added"] += stats.journal_rows_added
        return totals

    def backfill_vectors(self, *, agent_id: str | None = None) -> int:
        """把已有原子补写进向量索引（开启 MEMORY_VECTOR_ENABLED 后的一次性回填）。"""
        total = 0
        for scope in self._scopes(agent_id):
            with open_memory(self.tenant_id, scope) as memory:
                total += backfill_memory_vectors(memory)
        return total

    # ------------------------------------------------------------------
    # 提炼候选（L1）
    # ------------------------------------------------------------------

    def candidates(self, *, agent_id: str, status: str = "pending", limit: int = 50) -> list[CandidateItem]:
        with open_memory(self.tenant_id, agent_id) as memory:
            rows = memory.list_candidates(status=status, limit=limit)  # type: ignore[arg-type]
        return [
            CandidateItem(
                id=row.id,
                title=row.title,
                assertion=row.assertion,
                quote=row.verbatim_quote,
                status=row.status,
                confidence=row.confidence,
                importance=row.importance,
                subject=row.subject_name,
                created_at=_as_utc(row.created_at),
            )
            for row in rows
        ]

    @staticmethod
    def _candidate_guard_text(candidate: Any) -> str:
        return "\n".join(
            filter(
                None,
                (candidate.title, candidate.assertion, candidate.verbatim_quote, candidate.subject_name),
            )
        )

    def promote_candidate(self, *, agent_id: str, candidate_id: str) -> dict[str, int] | None:
        """走库的 5 项检查把候选晋升成原子；候选不存在返回 None。"""
        with open_memory(self.tenant_id, agent_id) as memory:
            candidate = memory.get_candidate(candidate_id)
            if candidate is None:
                return None
            guardrails.check_memory_write(self.db, self._candidate_guard_text(candidate))
            result = memory.promote_candidates([candidate])
        return {"promoted": result.promoted, "merged": result.merged}

    async def apromote_candidate(self, *, agent_id: str, candidate_id: str) -> dict[str, int] | None:
        with open_memory(self.tenant_id, agent_id) as memory:
            candidate = memory.get_candidate(candidate_id)
            if candidate is None:
                return None
            await guardrails.acheck_memory_write(self.db, self._candidate_guard_text(candidate))
            result = memory.promote_candidates([candidate])
        return {"promoted": result.promoted, "merged": result.merged}

    def reject_candidate(self, *, agent_id: str, candidate_id: str) -> bool:
        with open_memory(self.tenant_id, agent_id) as memory:
            if memory.get_candidate(candidate_id) is None:
                return False
            return memory.update_candidate_status(candidate_id, status="rejected", decided_by="user")

    def review_queue(self, agent_id: str, policy: dict[str, Any]) -> list[dict[str, Any]]:
        """统一的待审队列：事实候选 + 召回冲突，各带自己的动作。

        - ``candidate``：L1 候选，动作是晋升 / 丢弃（改事实）；
        - ``recall``：已是事实、但与人工资料冲突的原子，动作是保留 / 暂停召回（改注入）。

        同一条断言如果已经有候选，就不再重复列召回项，避免审两遍。
        """
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for status in ("pending", "conflict", "needs_review"):
            for item in self.candidates(agent_id=agent_id, status=status, limit=100):
                key = item.assertion.strip()
                if key in seen:
                    continue
                seen.add(key)
                items.append(
                    {
                        "kind": "candidate",
                        "id": item.id,
                        "content": item.assertion,
                        "quote": item.quote,
                        "status": item.status,
                        "confidence": item.confidence,
                        "importance": item.importance,
                        "subject": item.subject,
                        "actions": ["promote", "reject"],
                    }
                )
        for atom in self.review_candidates(agent_id, policy):
            key = atom.content.strip()
            if key in seen:
                continue
            seen.add(key)
            items.append(
                {
                    "kind": "recall",
                    "id": atom.id,
                    "content": atom.content,
                    "quote": "",
                    "status": "conflict",
                    "confidence": "",
                    "importance": "",
                    "subject": "",
                    "actions": ["keep", "suppress"],
                }
            )
        return items

    # ------------------------------------------------------------------
    # 手工文档（USER.md / MEMORY.md）语义对账
    # ------------------------------------------------------------------

    def manual_documents(self, agent_id: str, policy: dict[str, Any]) -> dict[str, str]:
        """把 Agent 上的人工资料映射成库认识的两份文档。"""
        return {
            "USER.md": str(policy.get("profile") or ""),
            "MEMORY.md": str(policy.get("instructions") or ""),
        }

    def review_status(self, *, agent_id: str, documents: dict[str, str]) -> dict[str, Any]:
        """只读对账状态：不调模型、不改数据。

        库只在 ``MemoryRuntime`` 上暴露这个只读入口，``MemoryService`` 没转发；
        这里直接用 runtime，避免为了一个状态查询去改搬运过来的源码。
        """
        with open_memory(self.tenant_id, agent_id) as memory:
            service = MemoryService(memory)
            return service._runtime.manual_document_review_status({"documents": documents})

    def reconcile(self, *, agent_id: str, documents: dict[str, str], model: str) -> dict[str, Any]:
        """语义对账：冲突的旧原子软失效并生成替换候选；不确定就不动。"""
        client = GatewayLLMClient(self.db, tenant_id=self.tenant_id, agent_id=agent_id, model=model)
        with open_memory(self.tenant_id, agent_id) as memory:
            service = MemoryService(memory, llm=client)
            return service.reconcile_manual_documents(documents)

    # ------------------------------------------------------------------
    # 情景（L2.5）与日志（L4）
    # ------------------------------------------------------------------

    def episodes(self, *, agent_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with open_memory(self.tenant_id, agent_id) as memory:
            rows = memory.list_episodes(limit=limit)
        return [
            {
                "id": row.id,
                "summary": row.summary,
                "quote": row.verbatim_quote,
                "emotion": row.emotion,
                "intensity": row.intensity,
                "topics": list(row.topics),
                "occurred_at": _as_utc(row.occurred_at),
            }
            for row in rows
        ]

    def journal(self, *, agent_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with open_memory(self.tenant_id, agent_id) as memory:
            rows = memory.list_journal(limit=limit)
        return [
            {
                "id": row.id,
                "action": row.action,
                "actor": row.actor,
                "note": row.note,
                "atom_id": row.target_atom_id,
                "candidate_id": row.target_candidate_id,
                "timestamp": _as_utc(row.timestamp),
            }
            for row in rows
        ]

    # ------------------------------------------------------------------
    # 统计与存储
    # ------------------------------------------------------------------

    def stats(self, *, agent_id: str | None = None) -> dict[str, int]:
        """按命名空间汇总层数：原子 / 待审候选 / 证据 / 情景。"""
        totals = {"atoms": 0, "candidates": 0, "raw_events": 0, "episodes": 0}
        for scope in self._scopes(agent_id):
            with open_memory(self.tenant_id, scope) as memory:
                totals["atoms"] += len(memory.list_atoms(limit=10000))
                totals["candidates"] += len(memory.list_candidates(status="pending", limit=1000))
                totals["raw_events"] += len(memory.list_raw(limit=10000))
                totals["episodes"] += len(memory.list_episodes(limit=10000))
        return totals

    def storage(self) -> dict[str, Any]:
        kind, config = backend_spec(self.tenant_id)
        if kind != "sqlite":
            return {"backend": "postgres", "bytes": 0}
        path = Path(str(config["db_path"]))
        return {
            "backend": "sqlite",
            "path": str(path),
            "bytes": path.stat().st_size if path.exists() else 0,
        }

    # ------------------------------------------------------------------
    # 全量迁移（.hmpkg：L0-L4 都在包里，丢不了证据链）
    # ------------------------------------------------------------------

    def pack_agent(self, agent_id: str) -> bytes:
        """把一个 Agent 命名空间打成 .hmpkg；SQLite 后端才有文件可打。"""
        kind, config = backend_spec(self.tenant_id)
        if kind != "sqlite":
            raise NotImplementedError("hmpkg 迁移目前只支持 SQLite 后端")
        source = SourceInfo(
            host_kind="agent",
            db_path=str(config["db_path"]),
            namespace=namespace_for(self.tenant_id, agent_id),
        )
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "agent.hmpkg"
            pack(source, out=out)
            return out.read_bytes()

    def adopt_package(self, agent_id: str, data: bytes, *, on_conflict: str = "skip") -> dict[str, Any]:
        """把 .hmpkg 导入到目标 Agent 的命名空间；冲突条目默认跳过。"""
        kind, config = backend_spec(self.tenant_id)
        if kind != "sqlite":
            raise NotImplementedError("hmpkg 迁移目前只支持 SQLite 后端")
        with TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "agent.hmpkg"
            pkg.write_bytes(data)
            summary = adopt(
                pkg,
                "agent",
                target_namespace=namespace_for(self.tenant_id, agent_id),
                target_db_path=str(config["db_path"]),
                on_conflict=on_conflict,  # type: ignore[arg-type]
            )
        return {
            "applied": summary.applied,
            "skipped": summary.skipped,
            "errors": list(summary.errors),
            "already_adopted": summary.already_adopted,
            "applied_by_table": dict(summary.applied_by_table),
        }

    def review_candidates(self, agent_id: str, policy: dict[str, Any]) -> list[MemoryItem]:
        """强记忆候选：与人工资料词法重合、且来自会话的自动记忆。

        判定用宿主自己的分词/打分（``memory.py``），因为「该不该拦住」是产品规则，
        不是库的召回算法。
        """
        MEMORY_REVIEW_THRESHOLD = _load_memory().MEMORY_REVIEW_THRESHOLD
        score = _load_memory().score
        tokens = _load_memory().tokens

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


async def import_agent_memories(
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
        await store.asave(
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
