"""知识图谱抽取：把一个片段交给聊天模型，产出实体与关系。

模型输出是**不可信输入**：解析时限制实体/关系数量、截断长度、丢弃关系端点
不在实体列表里的条目，避免把模型幻觉直接写进图谱。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.core.tenancy import current_tenant
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import get_model_provider
from app.services.usage_reporting.quota import QuotaScope

ENTITY_TYPES = (
    "person",
    "organization",
    "location",
    "product",
    "technology",
    "event",
    "document",
    "concept",
    "time",
    "other",
)
MAX_ENTITIES_PER_CHUNK = 15
MAX_RELATIONS_PER_CHUNK = 20
_MAX_NAME_CHARS = 80
_MAX_LABEL_CHARS = 60
_MAX_DESCRIPTION_CHARS = 300
MAX_OUTPUT_TOKENS = 4096


PROMPT = """You extract a knowledge graph from one passage of a document.

Return ONLY a JSON object, with no prose and no code fence:
{{"entities":[{{"name":"...","type":"...","description":"..."}}],
"relations":[{{"source":"...","target":"...","relation":"...","description":"...","strength":7}}]}}

Rules:
- Entities are the people, organizations, places, products, systems, events, documents,
  concepts and dates the passage is actually about. Skip pronouns and generic words.
- "type" is one of: {types}.
- Use each entity's full name as written in the passage, and reuse exactly that spelling
  in "source" and "target". Both ends of a relation must be listed entities.
- "relation" is a short phrase naming how source relates to target; "description" is one
  sentence grounded in the passage.
- "strength" is an integer from 1 to 10: how explicitly the passage states the relation.
- Write names, relations and descriptions in the language of the passage.
- At most {max_entities} entities and {max_relations} relations.
- If nothing qualifies, return {{"entities":[],"relations":[]}}.

Document: {filename}
Passage:
\"\"\"
{text}
\"\"\"
"""


@dataclass(frozen=True)
class ChunkEntity:
    name: str
    type: str = ""
    description: str = ""


@dataclass(frozen=True)
class ChunkRelation:
    source: str
    target: str
    label: str
    description: str = ""
    strength: float = 5.0


@dataclass(frozen=True)
class ChunkGraph:
    ordinal: int
    entities: tuple[ChunkEntity, ...] = ()
    relations: tuple[ChunkRelation, ...] = ()


def entity_key(name: str) -> str:
    """实体归一化：只折叠大小写与空白，保留原文用于展示。"""
    return " ".join(str(name or "").split()).casefold()


def _clip(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].strip()


def _strength(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 5.0
    try:
        number = float(value)
    except ValueError:
        return 5.0
    return min(max(number, 1.0), 10.0)


def _decode(reply: str) -> dict[str, Any]:
    text = (reply or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("知识图谱抽取没有返回 JSON 对象")
    try:
        decoded = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError("知识图谱抽取返回了无效 JSON") from exc
    if not isinstance(decoded, dict):
        raise ValueError("知识图谱抽取没有返回 JSON 对象")
    return decoded


def parse_extraction(reply: str, *, ordinal: int) -> ChunkGraph:
    decoded = _decode(reply)
    entities: dict[str, ChunkEntity] = {}
    raw_entities = decoded.get("entities")
    for item in raw_entities if isinstance(raw_entities, list) else []:
        if not isinstance(item, dict):
            continue
        name = _clip(item.get("name"), _MAX_NAME_CHARS)
        key = entity_key(name)
        if len(key) < 2 or key in entities or len(entities) >= MAX_ENTITIES_PER_CHUNK:
            continue
        kind = _clip(item.get("type"), 30).lower()
        entities[key] = ChunkEntity(
            name=name,
            type=kind if kind in ENTITY_TYPES else "other",
            description=_clip(item.get("description"), _MAX_DESCRIPTION_CHARS),
        )

    relations: dict[tuple[str, str, str], ChunkRelation] = {}
    raw_relations = decoded.get("relations")
    for item in raw_relations if isinstance(raw_relations, list) else []:
        if not isinstance(item, dict) or len(relations) >= MAX_RELATIONS_PER_CHUNK:
            continue
        source = entity_key(_clip(item.get("source"), _MAX_NAME_CHARS))
        target = entity_key(_clip(item.get("target"), _MAX_NAME_CHARS))
        label = _clip(item.get("relation"), _MAX_LABEL_CHARS)
        if source not in entities or target not in entities or source == target or not label:
            continue
        relations.setdefault(
            (source, target, label.casefold()),
            ChunkRelation(
                source=entities[source].name,
                target=entities[target].name,
                label=label,
                description=_clip(item.get("description"), _MAX_DESCRIPTION_CHARS),
                strength=_strength(item.get("strength")),
            ),
        )
    return ChunkGraph(ordinal=ordinal, entities=tuple(entities.values()), relations=tuple(relations.values()))


async def extract_chunk(
    db,
    *,
    model: str,
    filename: str,
    ordinal: int,
    text: str,
) -> ChunkGraph:
    """调用聊天模型抽取一个片段；模型输出解析失败时抛 ValueError。"""
    gateway = Gateway(
        scope=QuotaScope(tenant_id=current_tenant()),
        db=db,
        default_provider_factory=lambda: get_model_provider(),
    )
    messages = [
        {
            "role": "user",
            "content": PROMPT.format(
                types=", ".join(ENTITY_TYPES),
                max_entities=MAX_ENTITIES_PER_CHUNK,
                max_relations=MAX_RELATIONS_PER_CHUNK,
                filename=filename,
                text=text,
            ),
        }
    ]
    reply = await gateway.generate(model=model, messages=messages)
    return parse_extraction(reply.text, ordinal=ordinal)
