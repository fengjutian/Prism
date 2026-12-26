"""Model-assisted entity coreference suggestions for a knowledge graph."""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import Principal
from app.core.tenancy import current_tenant
from app.models.knowledge import KnowledgeDocument, KnowledgeGraphEntity
from app.services.governance import abac, sensitivity
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.local_catalog import effective_default_model
from app.services.model_providers.model_gateway import get_model_provider
from app.services.usage_reporting.quota import QuotaScope

logger = logging.getLogger(__name__)
MAX_ENTITY_NAMES = 80


def _model_name(model: str = "") -> str:
    return (model or settings.knowledge_graph_model or effective_default_model()).strip()


def _visible_names(
    db: Session,
    base_id: str,
    principal: Principal | None,
) -> list[tuple[str, str]]:
    allowed = abac.member_sensitivity_limit(db, principal) if principal is not None else sensitivity.HIGHEST
    document_ids: set[str] | None = None
    if allowed != sensitivity.HIGHEST:
        document_ids = {
            row.id
            for row in db.execute(
                select(KnowledgeDocument.id, KnowledgeDocument.sensitivity).where(
                    KnowledgeDocument.knowledge_base_id == base_id
                )
            ).all()
            if not sensitivity.exceeds(row.sensitivity, allowed)
        }
        if not document_ids:
            return []
    statement = (
        select(
            KnowledgeGraphEntity.name_key,
            func.min(KnowledgeGraphEntity.name).label("name"),
        )
        .where(KnowledgeGraphEntity.knowledge_base_id == base_id)
        .group_by(KnowledgeGraphEntity.name_key)
        .order_by(func.count(KnowledgeGraphEntity.id).desc(), KnowledgeGraphEntity.name_key)
        .limit(MAX_ENTITY_NAMES)
    )
    if document_ids is not None:
        statement = statement.where(KnowledgeGraphEntity.document_id.in_(document_ids))
    return [(row.name_key, row.name or row.name_key) for row in db.execute(statement).all()]


def _parse_groups(reply: str, names: dict[str, str]) -> list[dict[str, Any]]:
    text = (reply or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].lstrip()
    try:
        payload = json.loads(text)
    except ValueError:
        start = text.find("[")
        end = text.rfind("]")
        if start < 0 or end <= start:
            return []
        try:
            payload = json.loads(text[start : end + 1])
        except ValueError:
            return []
    if not isinstance(payload, list):
        return []
    groups: list[dict[str, Any]] = []
    seen_canonical: set[str] = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        canonical_key = str(item.get("canonical") or "").strip().casefold()
        if canonical_key not in names or canonical_key in seen_canonical:
            continue
        aliases = []
        for raw in item.get("aliases") or []:
            alias_key = str(raw or "").strip().casefold()
            if alias_key in names and alias_key != canonical_key and alias_key not in aliases:
                aliases.append(alias_key)
        if not aliases:
            continue
        seen_canonical.add(canonical_key)
        groups.append(
            {
                "canonical_key": canonical_key,
                "canonical_name": names[canonical_key],
                "alias_keys": aliases,
                "alias_names": [names[key] for key in aliases],
            }
        )
    return groups


async def suggest_groups(
    db: Session,
    base_id: str,
    *,
    principal: Principal | None = None,
    model: str = "",
) -> list[dict[str, Any]]:
    names_list = _visible_names(db, base_id, principal)
    if len(names_list) < 2:
        return []
    names = dict(names_list)
    listing = "\n".join(f"- {name}" for _key, name in names_list)
    prompt = (
        "你是实体消歧器。下面是从同一知识库抽取的实体名。请找出明确指向同一实体的别名组。"
        '只输出 JSON 数组，每项为 {"canonical": "规范名", "aliases": ["别名1", "别名2"]}；'
        "只能在给定名字里选，不要编造；没有明确同义关系就输出 []。\n\n"
        f"实体名：\n{listing}"
    )
    model_name = _model_name(model)
    try:
        gateway = Gateway(
            scope=QuotaScope(tenant_id=current_tenant()),
            db=db,
            default_provider_factory=lambda: get_model_provider(),
        )
        reply = await gateway.generate(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception:  # noqa: BLE001 - 消歧失败不阻断调用方
        logger.warning("knowledge graph coreference suggestion failed", exc_info=True)
        return []
    return _parse_groups(reply.text or "", names)
