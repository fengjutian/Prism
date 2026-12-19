"""可选的记忆库向量索引与本产品 Embedding 适配。

上游 ``prism_memory`` 接受任意实现 ``VectorIndex`` / ``EmbeddingProvider`` 协议的对象。
这里用 SQLite 文件做持久化（每个租户一个文件，按记忆命名空间隔离），并复用知识库
现有的 Embedding 配置（本地哈希 / ONNX / 远程），不引入额外向量数据库依赖。

默认关闭：只有 ``MEMORY_VECTOR_ENABLED=true`` 时 ``open_memory`` 才会注入。
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
from pathlib import Path
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)


def _vector_root() -> Path:
    if settings.memory_dir:
        return Path(settings.memory_dir)
    url = settings.database_url
    if url.startswith("sqlite:///"):
        database = Path(url.removeprefix("sqlite:///"))
        return database.parent / "memory"
    return Path("data/memory")


def _token(value: str) -> str:
    return "".join(char for char in value if char.isalnum())[:32]


def vector_db_path(tenant_id: str) -> Path:
    root = _vector_root()
    root.mkdir(parents=True, exist_ok=True)
    return root / f"tenant-{_token(tenant_id)}-vectors.sqlite"


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


class LocalVectorIndex:
    """SQLite 持久化的向量索引（余弦相似度，按 namespace 隔离）。"""

    def __init__(self, *, path: Path, namespace: str) -> None:
        self._path = Path(path)
        self._namespace = namespace
        self._dimension: int | None = None
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self._path), timeout=15)
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _init_schema(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_vectors (
                    namespace TEXT NOT NULL,
                    atom_id TEXT NOT NULL,
                    embedding TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (namespace, atom_id)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_vector_meta (
                    namespace TEXT PRIMARY KEY,
                    dimension INTEGER NOT NULL
                )
                """
            )

    def ensure_collection(self, vector_size: int) -> None:
        if vector_size <= 0:
            raise ValueError("vector_size must be positive")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT dimension FROM memory_vector_meta WHERE namespace = ?", (self._namespace,)
            ).fetchone()
            if row is not None and int(row[0]) != vector_size:
                raise ValueError(
                    f"namespace {self._namespace!r} 的向量维度已记录为 {row[0]}，当前 embedding 为 {vector_size}"
                )
            connection.execute(
                "INSERT OR IGNORE INTO memory_vector_meta (namespace, dimension) VALUES (?, ?)",
                (self._namespace, vector_size),
            )
        self._dimension = vector_size

    def upsert(self, atom_id: str, embedding: list[float], payload: dict[str, object]) -> None:
        if self._dimension is not None and len(embedding) != self._dimension:
            raise ValueError("embedding dimension does not match the collection")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO memory_vectors (namespace, atom_id, embedding, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(namespace, atom_id) DO UPDATE SET
                    embedding = excluded.embedding,
                    payload = excluded.payload
                """,
                (
                    self._namespace,
                    atom_id,
                    json.dumps(embedding),
                    json.dumps(payload, ensure_ascii=False, default=str),
                ),
            )

    def search(
        self,
        embedding: list[float],
        *,
        limit: int = 10,
        where: dict[str, object] | None = None,
    ) -> list[str]:
        if limit <= 0:
            return []
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT atom_id, embedding, payload FROM memory_vectors WHERE namespace = ?",
                (self._namespace,),
            ).fetchall()
        scored: list[tuple[float, str]] = []
        for atom_id, raw_embedding, raw_payload in rows:
            try:
                candidate = json.loads(raw_embedding)
                payload = json.loads(raw_payload)
            except (TypeError, ValueError):
                continue
            if not isinstance(candidate, list) or len(candidate) != len(embedding):
                continue
            if where and any(payload.get(key) != value for key, value in where.items()):
                continue
            scored.append((_cosine(embedding, candidate), atom_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [atom_id for _, atom_id in scored[:limit]]

    def delete(self, atom_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM memory_vectors WHERE namespace = ? AND atom_id = ?",
                (self._namespace, atom_id),
            )


class KnowledgeEmbeddingAdapter:
    """把知识库的批量 EmbeddingProvider 适配成上游的单文本协议。"""

    def __init__(self) -> None:
        from app.services.knowledge_base.embeddings import get_embedding_provider

        self._provider = get_embedding_provider()

    def embed(self, text: str) -> list[float]:
        return self._provider.embed([text])[0]

    @property
    def vector_size(self) -> int:
        return int(getattr(self._provider, "dimension", 0) or 0)


def backfill_memory_vectors(memory: Any, *, limit: int = 100_000) -> int:
    """把已有原子重新写入向量索引（开启向量后用于补齐历史记忆）。"""
    index = memory.vector_index
    provider = memory.embedding_provider
    if index is None or provider is None:
        return 0
    count = 0
    for atom in memory.list_atoms(limit=limit):
        embedding = provider.embed(atom.assertion)
        payload = {
            "entity_id": atom.entity_id or "",
            "occurred_at": atom.occurred_at.isoformat(),
            "importance": atom.importance,
            "confidence": atom.confidence,
        }
        index.upsert(atom.id, embedding, payload)
        count += 1
    return count


def build_memory_vector(
    *, tenant_id: str, namespace: str
) -> tuple[LocalVectorIndex, KnowledgeEmbeddingAdapter] | None:
    """按配置构造向量索引；不可用（缺依赖/维度冲突）时返回 None 并降级。"""
    if not settings.memory_vector_enabled:
        return None
    try:
        adapter = KnowledgeEmbeddingAdapter()
        index = LocalVectorIndex(path=vector_db_path(tenant_id), namespace=namespace)
        dimension = adapter.vector_size
        if dimension:
            index.ensure_collection(dimension)
        return index, adapter
    except Exception:  # noqa: BLE001 - 可选增强层失败不能阻断词法记忆读写
        logger.warning("memory vector index unavailable; falling back to lexical recall", exc_info=True)
        return None
