"""平台级内容审核策略模板：种子、版本快照与租户覆盖。

模板与版本是全局数据；覆盖按租户隔离。``guardrails.POLICY_TEMPLATES`` 是内置
模板的种子来源，首次访问时补齐，平台管理员之后可以在线编辑。
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import (
    GuardrailPolicyTemplate,
    GuardrailPolicyTemplateOverride,
    GuardrailPolicyTemplateVersion,
)
from app.services.governance import guardrails


def normalize_template_policies(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list) or not items:
        raise ValueError("模板至少需要一条策略")
    if len(items) > 50:
        raise ValueError("模板最多包含 50 条策略")
    return [guardrails.normalize_policy_document(item) for item in items]


def _record_version(db: Session, template: GuardrailPolicyTemplate, actor: str) -> None:
    db.add(
        GuardrailPolicyTemplateVersion(
            template_id=template.id,
            version=template.version,
            name=template.name,
            description=template.description,
            policies=template.policies,
            created_by=actor,
        )
    )


def ensure_builtin_templates(db: Session) -> None:
    """补齐缺失的内置模板；已存在的（包括被平台管理员改过的）不覆盖。"""
    changed = False
    for raw in guardrails.POLICY_TEMPLATES:
        if db.get(GuardrailPolicyTemplate, raw["id"]) is not None:
            continue
        policies = normalize_template_policies(raw["policies"])
        template = GuardrailPolicyTemplate(
            id=raw["id"],
            name=raw["name"],
            description=raw.get("description") or "",
            policies=policies,
            version=1,
            enabled=True,
            is_builtin=True,
            created_by="system",
        )
        db.add(template)
        db.flush()
        _record_version(db, template, "system")
        changed = True
    if changed:
        db.flush()


def create_template(
    db: Session,
    *,
    name: str,
    description: str,
    policies: list[dict[str, Any]],
    enabled: bool,
    actor: str,
) -> GuardrailPolicyTemplate:
    template = GuardrailPolicyTemplate(
        id=str(uuid4()),
        name=name.strip(),
        description=description.strip(),
        policies=policies,
        version=1,
        enabled=enabled,
        is_builtin=False,
        created_by=actor,
    )
    db.add(template)
    db.flush()
    _record_version(db, template, actor)
    db.flush()
    return template


def update_template(
    db: Session,
    template: GuardrailPolicyTemplate,
    *,
    name: str | None,
    description: str | None,
    policies: list[dict[str, Any]] | None,
    enabled: bool | None,
    actor: str,
) -> GuardrailPolicyTemplate:
    if name is not None:
        template.name = name.strip()
    if description is not None:
        template.description = description.strip()
    if policies is not None:
        template.policies = policies
    if enabled is not None:
        template.enabled = enabled
    template.version += 1
    _record_version(db, template, actor)
    db.flush()
    return template


def restore_template_version(
    db: Session,
    template: GuardrailPolicyTemplate,
    version: GuardrailPolicyTemplateVersion,
    *,
    actor: str,
) -> GuardrailPolicyTemplate:
    template.name = version.name
    template.description = version.description
    template.policies = version.policies
    template.version += 1
    _record_version(db, template, actor)
    db.flush()
    return template


def get_override(
    db: Session, *, tenant_id: str, template_id: str
) -> GuardrailPolicyTemplateOverride | None:
    return db.scalar(
        select(GuardrailPolicyTemplateOverride).where(
            GuardrailPolicyTemplateOverride.tenant_id == tenant_id,
            GuardrailPolicyTemplateOverride.template_id == template_id,
        )
    )


def upsert_override(
    db: Session,
    *,
    template_id: str,
    tenant_id: str,
    enabled: bool,
    policies: list[dict[str, Any]] | None,
    actor: str,
) -> GuardrailPolicyTemplateOverride:
    override = get_override(db, tenant_id=tenant_id, template_id=template_id)
    if override is None:
        override = GuardrailPolicyTemplateOverride(
            tenant_id=tenant_id,
            template_id=template_id,
            enabled=enabled,
            policies=policies,
            created_by=actor,
        )
        db.add(override)
    else:
        override.enabled = enabled
        override.policies = policies
    db.flush()
    return override


def delete_override(db: Session, *, tenant_id: str, template_id: str) -> bool:
    override = get_override(db, tenant_id=tenant_id, template_id=template_id)
    if override is None:
        return False
    db.delete(override)
    db.flush()
    return True


def effective_policies(
    template: GuardrailPolicyTemplate, override: GuardrailPolicyTemplateOverride | None
) -> list[dict[str, Any]]:
    if override is not None and override.policies is not None:
        return list(override.policies)
    return list(template.policies or [])


def is_effective_enabled(
    template: GuardrailPolicyTemplate, override: GuardrailPolicyTemplateOverride | None
) -> bool:
    return bool(template.enabled and (override is None or override.enabled))


def template_payload(
    template: GuardrailPolicyTemplate, override: GuardrailPolicyTemplateOverride | None = None
) -> dict[str, Any]:
    policies = effective_policies(template, override)
    return {
        "id": template.id,
        "name": template.name,
        "description": template.description,
        "version": template.version,
        "enabled": template.enabled,
        "effective_enabled": is_effective_enabled(template, override),
        "is_builtin": template.is_builtin,
        "policy_count": len(policies),
        "policies": policies,
        "overridden": override is not None,
        "override_enabled": override.enabled if override is not None else True,
        "created_by": template.created_by,
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }
