"""治理能力：语义缓存管理 + Prompt 防火墙策略。

两条能力都默认关闭；这里的接口只负责「开/关、配置、看命中」。
真正的读写发生在运行时（`services/agents/semantic_cache.py` / `services/governance/guardrails.py`）。

按资源拆开了：策略快照与策略模板在 `guardrail_snapshots.py`，
事件、统计与模拟在 `guardrail_events.py`。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import Agent, GuardrailEvent, GuardrailPolicy, GuardrailPolicySnapshot
from app.schemas.dto import (
    GuardrailPolicyCreate,
    GuardrailPolicyImport,
    GuardrailPolicyRead,
    GuardrailPolicyUpdate,
    SemanticCacheStatsRead,
)
from app.services.agents import semantic_cache
from app.services.audit.service import AuditService
from app.services.governance import guardrails

router = APIRouter(prefix="/api/v1", tags=["governance"])


# ------------------------------------------------------------ 语义缓存


@router.get(
    "/agents/{agent_id}/semantic-cache",
    response_model=SemanticCacheStatsRead,
)
def cache_stats(
    agent_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    return semantic_cache.stats(db, agent_id)


@router.delete(
    "/agents/{agent_id}/semantic-cache",
    status_code=status.HTTP_204_NO_CONTENT,
)
def clear_cache(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    removed = semantic_cache.clear(db, agent_id)
    AuditService(db).record(
        action="semantic_cache.clear",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="清空语义缓存",
        detail={"removed": removed},
    )
    db.commit()


# ------------------------------------------------------------ Prompt 防火墙


@router.get("/guardrails/presets")
def guardrail_presets(_principal: Principal = Depends(require_permission(READ))):
    """创建策略时的起点；返回的是常量，不是运行中的策略。"""
    return {"presets": guardrails.PRESET_RULES}


@router.get("/guardrails/policies", response_model=list[GuardrailPolicyRead])
def list_guardrail_policies(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return db.scalars(select(GuardrailPolicy).order_by(GuardrailPolicy.created_at.desc())).all()


def _checked_rules(rules: list[dict]) -> list[dict[str, str]]:
    try:
        return guardrails.validate_rules(rules)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _model_parts(payload: GuardrailPolicyCreate) -> tuple[list[dict], dict, str]:
    if payload.kind == "grounding":
        if payload.direction != "output":
            raise AppError(ErrorCode.VALIDATION_ERROR, "grounding rail 只支持 output", status_code=422)
        if payload.action not in ("block", "log"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "grounding rail 只支持 block / log 动作", status_code=422)
        try:
            config = guardrails.validate_grounding_config(payload.config)
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    else:
        if payload.direction not in guardrails._MODEL_DIRECTIONS:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "模型 rail 暂不支持该作用面（mem_write 除外）",
                status_code=422,
            )
        if payload.action not in ("block", "log"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 只支持 block / log 动作", status_code=422)
        try:
            config = guardrails.validate_model_config(payload.config)
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    model = payload.model.strip() or settings.model_name
    if not model:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "模型 rail 必须指定 model，或在服务端配置 MODEL_NAME",
            status_code=422,
        )
    return [], config, model


def _snapshot_current(db: Session, principal: Principal, note: str) -> GuardrailPolicySnapshot:
    current = (
        db.scalar(
            select(func.max(GuardrailPolicySnapshot.version)).where(
                GuardrailPolicySnapshot.tenant_id == principal.tenant_id
            )
        )
        or 0
    )
    policies = db.scalars(select(GuardrailPolicy).order_by(GuardrailPolicy.name.asc())).all()
    docs = [guardrails.policy_document(policy) for policy in policies]
    snapshot = GuardrailPolicySnapshot(
        tenant_id=principal.tenant_id,
        version=current + 1,
        note=note[:200],
        payload=docs,
        policy_count=len(docs),
        created_by=principal.key_id or "",
    )
    db.add(snapshot)
    db.flush()
    return snapshot


def _normalize_documents(items: list[dict]) -> list[dict]:
    normalized: list[dict] = []
    seen: set[str] = set()
    for item in items:
        try:
            doc = guardrails.normalize_policy_document(item)
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
        if doc["name"] in seen:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"策略名重复：{doc['name']}", status_code=422)
        seen.add(doc["name"])
        normalized.append(doc)
    return normalized


def _apply_documents(db: Session, principal: Principal, docs: list[dict], *, replace: bool) -> tuple[int, int]:
    existing = {policy.name: policy for policy in db.scalars(select(GuardrailPolicy)).all()}
    if replace:
        keep = {doc["name"] for doc in docs}
        for policy in existing.values():
            if policy.name not in keep:
                db.execute(delete(GuardrailEvent).where(GuardrailEvent.policy_id == policy.id))
                db.delete(policy)
        existing = {name: row for name, row in existing.items() if name in keep}
    created = updated = 0
    for doc in docs:
        row = existing.get(doc["name"])
        if row is None:
            db.add(GuardrailPolicy(tenant_id=principal.tenant_id, **doc))
            created += 1
        else:
            for key, value in doc.items():
                setattr(row, key, value)
            updated += 1
    db.flush()
    return created, updated


@router.post(
    "/guardrails/policies",
    response_model=GuardrailPolicyRead,
    status_code=status.HTTP_201_CREATED,
)
def create_guardrail_policy(
    payload: GuardrailPolicyCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    if payload.kind in ("model", "grounding"):
        rules, config, model = _model_parts(payload)
    else:
        rules = _checked_rules(payload.rules)
        config, model = {}, ""
    if db.scalar(select(GuardrailPolicy.id).where(GuardrailPolicy.name == payload.name)):
        raise AppError(ErrorCode.CONFLICT, "同名策略已存在", status_code=409)
    policy = GuardrailPolicy(
        name=payload.name,
        direction=payload.direction,
        action=payload.action,
        kind=payload.kind,
        rules=rules,
        config=config,
        model=model,
        timeout_seconds=payload.timeout_seconds,
        failure_policy=payload.failure_policy,
        enabled=payload.enabled,
    )
    db.add(policy)
    db.flush()
    AuditService(db).record(
        action="guardrail.policy.create",
        actor=principal_actor(principal),
        resource=f"guardrail:{policy.id}",
        decision="allow",
        reason="创建内容审核策略",
        detail={
            "name": policy.name,
            "direction": policy.direction,
            "action": policy.action,
            "kind": policy.kind,
        },
    )
    db.commit()
    db.refresh(policy)
    return policy


@router.patch("/guardrails/policies/{policy_id}", response_model=GuardrailPolicyRead)
def update_guardrail_policy(
    policy_id: str,
    payload: GuardrailPolicyUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    policy = get_or_404(db, GuardrailPolicy, policy_id, "GuardrailPolicy")
    data = payload.model_dump(exclude_unset=True)
    if policy.kind in ("model", "grounding"):
        if "rules" in data:
            raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 不使用 rules", status_code=422)
        final_direction = data.get("direction", policy.direction)
        if policy.kind == "grounding":
            if final_direction != "output":
                raise AppError(ErrorCode.VALIDATION_ERROR, "grounding rail 只支持 output", status_code=422)
        elif final_direction not in guardrails._MODEL_DIRECTIONS:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "模型 rail 暂不支持该作用面（mem_write 除外）",
                status_code=422,
            )
        final_action = data.get("action", policy.action)
        if final_action not in ("block", "log"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 只支持 block / log 动作", status_code=422)
        if "config" in data and data["config"] is not None:
            try:
                validator = (
                    guardrails.validate_grounding_config
                    if policy.kind == "grounding"
                    else guardrails.validate_model_config
                )
                data["config"] = validator(data["config"])
            except ValueError as exc:
                raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    else:
        if "rules" in data and data["rules"] is not None:
            data["rules"] = _checked_rules(data["rules"])
        if data.get("config"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "正则 rail 不使用 config", status_code=422)
        if data.get("model"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "正则 rail 不使用 model", status_code=422)
    for key, value in data.items():
        setattr(policy, key, value)
    db.flush()
    AuditService(db).record(
        action="guardrail.policy.update",
        actor=principal_actor(principal),
        resource=f"guardrail:{policy.id}",
        decision="allow",
        reason="修改内容审核策略",
        detail={"fields": sorted(data)},
    )
    db.commit()
    db.refresh(policy)
    return policy


@router.get("/guardrails/policies/export")
def export_guardrail_policies(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """导出当前租户的声明式策略，可落文件后跨环境导入。"""
    return guardrails.export_document(db)


@router.post("/guardrails/policies/import")
def import_guardrail_policies(
    payload: GuardrailPolicyImport,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    docs = _normalize_documents(payload.policies)
    snapshot = _snapshot_current(db, principal, "导入前自动快照")
    created, updated = _apply_documents(db, principal, docs, replace=payload.replace)
    AuditService(db).record(
        action="guardrail.policy.import",
        actor=principal_actor(principal),
        resource="guardrail:policies",
        decision="allow",
        reason="导入内容审核策略",
        detail={
            "created": created,
            "updated": updated,
            "replace": payload.replace,
            "snapshot_version": snapshot.version,
        },
    )
    db.commit()
    return {"created": created, "updated": updated, "snapshot_version": snapshot.version}


@router.get("/guardrails/rail-types")
def guardrail_rail_types(_principal: Principal = Depends(require_permission(READ))):
    """声明式 rail 的种类与阶段；界面与集成方据此构造策略。"""
    return {
        "stages": guardrails.STAGES,
        "actions": sorted(guardrails.ACTIONS),
        "failure_policies": ["fail_closed", "fail_open"],
        "kinds": {
            "regex": {"directions": sorted(guardrails.DIRECTIONS), "requires": ["rules"]},
            "model": {"directions": sorted(guardrails._MODEL_DIRECTIONS), "requires": ["model", "config.prompt"]},
            "grounding": {
                "directions": ["output"],
                "requires": ["model", "evidence"],
                "config_prompt": "optional",
            },
        },
        "async_only": ["model", "grounding"],
    }


@router.delete(
    "/guardrails/policies/{policy_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_guardrail_policy(
    policy_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    policy = get_or_404(db, GuardrailPolicy, policy_id, "GuardrailPolicy")
    db.execute(delete(GuardrailEvent).where(GuardrailEvent.policy_id == policy_id))
    db.delete(policy)
    AuditService(db).record(
        action="guardrail.policy.delete",
        actor=principal_actor(principal),
        resource=f"guardrail:{policy_id}",
        decision="allow",
        reason="删除内容审核策略",
    )
    db.commit()
