"""长期记忆的宿主语义：注入块、人工资料、会话提炼。

存储与召回在 ``prism_memory``；本模块只决定「注入什么、怎么渲染、按什么级别算」。
分词与打分保留下来，因为强记忆候选的判定用它们（产品规则），不走库的排序。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import Agent
from app.services.governance import sensitivity
from app.services.memory_store.library import LibraryStore, MemoryItem
from app.services.model_providers.model_gateway import ModelProvider

logger = logging.getLogger(__name__)

_CJK = re.compile(r"[\u4e00-\u9fff]")
_ASCII_WORD = re.compile(r"[a-z0-9_]{2,}")

DISTILL_SYSTEM_PROMPT = (
    "你是一个记忆提炼器。从给定对话里提取**值得长期记住**的事实，"
    "例如用户偏好、项目约定、明确结论、重要的外部约束。\n"
    "要求：\n"
    "1. 只提取确定性信息，不要猜测；\n"
    "2. 不要提取一次性闲聊或临时任务；\n"
    "3. 每条一句话，独立可读，不要出现「他/它」这类指代；\n"
    "4. 最多 {limit} 条。\n"
    '只输出 JSON 数组，形如 [{{"content": "...", "tags": ["偏好"]}}]，不要额外文字。'
)


def tokens(text: str) -> set[str]:
    """英文按词、中文按字符二元组切分。"""
    lowered = (text or "").lower()
    words = set(_ASCII_WORD.findall(lowered))
    chars = _CJK.findall(lowered)
    bigrams = {f"{chars[index]}{chars[index + 1]}" for index in range(len(chars) - 1)}
    # 单字也保留：查询很短时（如"预算"）二元组只有一个，单字能提高召回
    return words | bigrams | set(chars)


def score(query_tokens: set[str], content: str) -> float:
    if not query_tokens:
        return 0.0
    memory_tokens = tokens(content)
    if not memory_tokens:
        return 0.0
    hit = len(query_tokens & memory_tokens)
    return hit / len(query_tokens)


# 强记忆候选的判定阈值：与人工资料的词法重合度。
MEMORY_REVIEW_THRESHOLD = 0.12


def format_memory_block(items: list[MemoryItem]) -> str:
    if not items:
        return ""
    lines = [f"- {item.content}" for item in items]
    return "[相关记忆]\n" + "\n".join(lines)


@dataclass(frozen=True)
class MemoryBlock:
    """注入结果：文本 + 这段文本里最严的数据级别。

    级别跟着文本一起返回，而不是让调用方再查一次库：
    「注入到上下文的东西是什么级别」必须和「注入了什么」同时确定，
    否则中间任何一次重构都可能让级别悄悄掉回 L1。
    """

    text: str
    sensitivity: str = "L1"
    trace: dict[str, int | bool | str] | None = None


def _manual_text(policy: dict[str, Any]) -> str:
    return "\n".join(str(text) for text in (policy.get("profile"), policy.get("instructions")) if text)


def retrieve_block(
    db: Session,
    query: str,
    *,
    agent_id: str | None,
    limit: int,
) -> MemoryBlock:
    """给运行用的便捷入口：召回 + 渲染，失败一律降级为"没有记忆"。"""
    try:
        agent = db.get(Agent, agent_id) if agent_id else None
        policy: dict[str, Any] = (agent.memory_policy or {}) if agent else {}
        tenant_id = agent.tenant_id if agent else ""
        if not tenant_id:
            return MemoryBlock(text="", trace={"status": "unavailable"})
        store = LibraryStore(db, tenant_id)
        excluded = set(policy.get("suppressed_ids") or [])
        if agent_id:
            excluded.update(item.id for item in store.review_candidates(agent_id, policy))
        candidates = store.recall(query, agent_id=agent_id, limit=limit + len(excluded))
        eligible = [item for item in candidates if item.id not in excluded]
        items = eligible[:limit]
        manual = _manual_text(policy)
        trace: dict[str, int | bool | str] = {
            "candidates": len(candidates),
            "excluded": len(candidates) - len(eligible),
            "limited": len(eligible) - len(items),
            "selected": len(items),
            "manual": bool(manual),
        }
        recalled = format_memory_block(items)
        level = sensitivity.max_level(
            sensitivity.default_level() if manual else None,
            *(item.sensitivity for item in items),
        )
        if manual:
            return MemoryBlock(
                text=f"[User-maintained memory takes precedence over recalled memories]\n{manual}\n\n{recalled}",
                sensitivity=level,
                trace=trace,
            )
        return MemoryBlock(text=recalled, sensitivity=level, trace=trace)
    except Exception:
        logger.warning("memory retrieval failed", exc_info=True)
        return MemoryBlock(text="", trace={"status": "error"})


async def distill_conversation(
    provider: ModelProvider,
    *,
    model: str,
    transcript: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """把一段对话提炼成若干条记忆（由调用方负责落库）。"""
    reply = await provider.generate(
        model=model,
        messages=[
            {"role": "system", "content": DISTILL_SYSTEM_PROMPT.format(limit=limit)},
            {"role": "user", "content": transcript[:20000]},
        ],
        tools=None,
    )
    text = (reply.text or "").strip()
    if not text:
        return []

    # 容忍模型把 JSON 包在 ```json ... ``` 里
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("memory distill returned non-JSON", extra={"fields": {"preview": text[:200]}})
        return []

    if not isinstance(parsed, list):
        return []

    results: list[dict[str, Any]] = []
    for item in parsed[:limit]:
        if isinstance(item, str):
            content = item.strip()
            tags: list[str] = []
        elif isinstance(item, dict):
            content = str(item.get("content") or "").strip()
            raw_tags = item.get("tags") or []
            tags = [str(tag)[:40] for tag in raw_tags if isinstance(tag, str | int)][:10]
        else:
            continue
        if content:
            results.append({"content": content[:1000], "tags": tags})
    return results
