"""语义缓存（V1.2）。

**只缓存确定性问答。** 是否可缓存由运行时判定，不在这里猜：

* Agent 显式开启，且全局 `SEMANTIC_CACHE_ENABLED=true`；
* 没有工具、没有记忆/团队注入、没有图片/附件；
* 最终回答非空，且这一轮没有工具调用。

缓存键由「Agent + 配置指纹 + 归一化 prompt 的哈希」组成。配置指纹来自
实际发给模型的 system prompt（含技能与模式），所以改提示词/技能/模型后
旧条目自然不命中，不需要后台失效任务。

相似度用平台已有的 `local-hash-v1` 词面向量；先过一道词面特征硬门控，
避免短文本上的随机余弦把无关问题判成命中。它不懂同义改写——这是已知边界，
换成真 embedding 时只需替换 `get_embedding_provider()`。
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.result import affected_rows
from app.models.entities import Agent, SemanticCacheEntry, now_utc
from app.services.knowledge_base.embeddings import (
    cosine,
    get_embedding_provider,
    lexical_features,
)

_PUNCT = re.compile(r"[\s\u3000!-/:-@\[-`{-~，。！？；：、“”‘’（）【】《》]+")
logger = logging.getLogger(__name__)


def normalize_prompt(text: str) -> str:
    """归一化到「只保留内容」：去空白、标点，英文转小写。

    这样「你好！」与「你好」共享同一个哈希；再往后的近似问题交给向量。
    """
    return _PUNCT.sub("", (text or "").lower()).strip()


def prompt_hash(text: str) -> str:
    return hashlib.sha256(normalize_prompt(text).encode("utf-8")).hexdigest()


def config_fingerprint(model: str, system_prompt: str) -> str:
    """模型 + 实际 system prompt 的指纹。

    技能、模式、团队/记忆注入都会改变 system prompt；其中团队/记忆本来就不
    允许命中缓存，所以这里不单独拆字段。
    """
    raw = f"{model}\n\x00{system_prompt}".encode()
    return hashlib.sha256(raw).hexdigest()


def is_cacheable(
    *,
    agent: Agent | None,
    tool_names: list[str],
    memory_chars: int,
    team_chars: int,
    has_images: bool,
    content: str,
) -> bool:
    if not settings.semantic_cache_enabled or agent is None:
        return False
    if not getattr(agent, "semantic_cache_enabled", False):
        return False
    if tool_names or memory_chars > 0 or team_chars > 0 or has_images:
        return False
    # 附件在进入运行时之前已经被拼进 content；带附件的问题不是确定性输入。
    if "[Attachment:" in content or "[Image:" in content:
        return False
    return bool(normalize_prompt(content))


@dataclass(frozen=True)
class CacheHit:
    entry_id: str
    response: str
    score: float


def lookup(
    db: Session,
    *,
    agent_id: str,
    model: str,
    config_hash: str,
    prompt: str,
) -> CacheHit | None:
    if not settings.semantic_cache_enabled:
        return None
    normalized = normalize_prompt(prompt)
    if not normalized:
        return None

    now = now_utc()
    hashed = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    rows = db.scalars(
        select(SemanticCacheEntry)
        .where(
            SemanticCacheEntry.agent_id == agent_id,
            SemanticCacheEntry.config_hash == config_hash,
            SemanticCacheEntry.expires_at > now,
        )
        .order_by(SemanticCacheEntry.created_at.desc())
        .limit(max(1, settings.semantic_cache_max_entries))
    ).all()

    exact = next((row for row in rows if row.prompt_hash == hashed), None)
    if exact is not None:
        _touch(db, exact)
        return CacheHit(entry_id=exact.id, response=exact.response, score=1.0)

    features = lexical_features(normalized)
    if not features:
        return None
    provider = get_embedding_provider()
    query = provider.embed([normalized])[0]
    threshold = max(0.0, min(1.0, settings.semantic_cache_threshold))

    best: tuple[float, SemanticCacheEntry] | None = None
    for row in rows:
        # 向量维度必须一致：换了 embedding 实现时旧条目自然跳过。
        vector = row.embedding if isinstance(row.embedding, list) else []
        if len(vector) != len(query):
            continue
        score = cosine(query, vector)
        if score < threshold:
            continue
        if best is None or score > best[0]:
            best = (score, row)
    if best is None:
        return None
    score, entry = best
    _touch(db, entry)
    return CacheHit(entry_id=entry.id, response=entry.response, score=score)


def _touch(db: Session, entry: SemanticCacheEntry) -> None:
    entry.hit_count += 1
    entry.last_hit_at = now_utc()
    db.flush()


def store(
    db: Session,
    *,
    agent_id: str,
    model: str,
    config_hash: str,
    prompt: str,
    response: str,
) -> SemanticCacheEntry | None:
    if not settings.semantic_cache_enabled:
        return None
    normalized = normalize_prompt(prompt)
    if not normalized or not response.strip():
        return None
    hashed = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    ttl = max(60, int(settings.semantic_cache_ttl_seconds))
    expires = now_utc() + timedelta(seconds=ttl)

    existing = db.scalar(
        select(SemanticCacheEntry).where(
            SemanticCacheEntry.agent_id == agent_id,
            SemanticCacheEntry.config_hash == config_hash,
            SemanticCacheEntry.prompt_hash == hashed,
        )
    )
    if existing is not None:
        existing.response = response
        existing.model = model
        existing.expires_at = expires
        existing.created_at = now_utc()
        db.flush()
        return existing

    vector = get_embedding_provider().embed([normalized])[0]
    entry = SemanticCacheEntry(
        agent_id=agent_id,
        model=model,
        prompt_hash=hashed,
        config_hash=config_hash,
        embedding=vector,
        response=response,
        expires_at=expires,
    )
    db.add(entry)
    db.flush()
    _trim(db, agent_id)
    return entry


def _trim(db: Session, agent_id: str) -> None:
    """超出上限时删最旧的条目，避免单 Agent 无限增长。"""
    limit = max(1, settings.semantic_cache_max_entries)
    stale_ids = db.scalars(
        select(SemanticCacheEntry.id)
        .where(SemanticCacheEntry.agent_id == agent_id)
        .order_by(SemanticCacheEntry.created_at.desc())
        .offset(limit)
    ).all()
    if stale_ids:
        db.execute(delete(SemanticCacheEntry).where(SemanticCacheEntry.id.in_(stale_ids)))


def clear(db: Session, agent_id: str) -> int:
    result = db.execute(delete(SemanticCacheEntry).where(SemanticCacheEntry.agent_id == agent_id))
    return int(affected_rows(result) or 0)


def sweep(db: Session) -> int:
    """删除过期条目；由后台循环调用，返回删除行数。"""
    result = db.execute(delete(SemanticCacheEntry).where(SemanticCacheEntry.expires_at <= now_utc()))
    return int(affected_rows(result) or 0)


def stats(db: Session, agent_id: str) -> dict[str, int]:
    total, hits = db.execute(
        select(func.count(SemanticCacheEntry.id), func.coalesce(func.sum(SemanticCacheEntry.hit_count), 0)).where(
            SemanticCacheEntry.agent_id == agent_id
        )
    ).one()
    return {"entries": int(total or 0), "hits": int(hits or 0)}


async def sweep_loop() -> None:
    """后台清理过期条目。查询本身也会过滤过期，这里只是不让表无限增长。"""
    import asyncio

    from app.db.session import SessionLocal

    interval = max(60.0, settings.semantic_cache_sweep_tick_seconds)
    while True:
        try:
            await asyncio.sleep(interval)
            with SessionLocal() as db:
                sweep(db)
                db.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("semantic cache sweep failed")
