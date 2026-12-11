"""Skill 管理：可复用的指令包。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_SKILLS, Principal
from app.db.session import get_db
from app.models.entities import Skill
from app.schemas.dto import (
    AgentRef,
    ErrorEnvelope,
    Page,
    SkillCreate,
    SkillImport,
    SkillRead,
    SkillReferencesRead,
    SkillUpdate,
    as_read,
)
from app.services.audit.service import AuditService
from app.services.skills_catalog import skills as skill_service
from app.services.skills_catalog.builtin_skills import BUILTIN_REQUIREMENTS, builtin_requirement_met
from app.services.skills_catalog.skill_import import parse_skill_markdown

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "资源冲突"},
}

router = APIRouter(prefix="/api/v1", tags=["skills"], dependencies=[Depends(get_principal)])


@router.post(
    "/skills",
    response_model=SkillRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_skill(
    payload: SkillCreate,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    return _save_skill(payload, principal, db)


@router.post(
    "/skills/import",
    response_model=SkillRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def import_skill(
    payload: SkillImport,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    return _save_skill(parse_skill_markdown(payload.markdown), principal, db)


def _save_skill(payload: SkillCreate, principal: Principal, db: Session) -> Skill:
    if db.scalar(select(Skill).where(Skill.name == payload.name)) is not None:
        raise AppError(ErrorCode.CONFLICT, f"技能 {payload.name} 已存在", status_code=409)

    skill = Skill(**payload.model_dump())
    db.add(skill)
    AuditService(db).record(
        action="skill.create",
        actor=principal_actor(principal),
        resource=f"skill:{payload.name}",
        decision="allow",
        reason="创建技能",
        detail={"instructions_chars": len(payload.instructions)},
    )
    db.commit()
    db.refresh(skill)
    return skill


@router.get("/skills", response_model=Page[SkillRead])
def list_skills(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    total = count_rows(db, Skill)
    items = db.scalars(select(Skill).order_by(Skill.name).limit(limit).offset(offset)).all()
    return Page[SkillRead](items=as_read(SkillRead, items), total=total, limit=limit, offset=offset)


@router.get("/skills/{skill_id}", response_model=SkillRead, responses=_ERRORS)
def get_skill(
    skill_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return get_or_404(db, Skill, skill_id, "Skill")


@router.patch("/skills/{skill_id}", response_model=SkillRead, responses=_ERRORS)
def update_skill(
    skill_id: str,
    payload: SkillUpdate,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    skill = get_or_404(db, Skill, skill_id, "Skill")
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    if (
        changes.get("enabled") is True
        and skill.package_source == f"builtin:{skill.name}"
        and not builtin_requirement_met(skill.name)
    ):
        setting = BUILTIN_REQUIREMENTS[skill.name].upper()
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"启用 {skill.name} 前，请先配置 {setting} 并重启后端。",
            status_code=422,
        )
    for key, value in changes.items():
        setattr(skill, key, value)

    AuditService(db).record(
        action="skill.update",
        actor=principal_actor(principal),
        resource=f"skill:{skill.name}",
        decision="allow",
        reason="更新技能",
        detail={"changed_fields": sorted(changes)},
    )
    db.commit()
    db.refresh(skill)
    return skill


@router.get("/skills/{skill_id}/references", response_model=SkillReferencesRead, responses=_ERRORS)
def skill_references(
    skill_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """谁在引用这个技能。

    界面要能在删除**之前**告诉用户「这个技能还被 N 个 Agent 用着」，
    否则用户只能在点下删除之后才吃一个 409。
    """
    skill = get_or_404(db, Skill, skill_id, "Skill")
    agents = skill_service.find_referencing_agents(db, skill.name)
    return SkillReferencesRead(
        skill=skill.name,
        agents=[AgentRef(id=agent.id, name=agent.name) for agent in agents],
    )


@router.delete(
    "/skills/{skill_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_skill(
    skill_id: str,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    """删除一个没有被引用的技能。

    **有 Agent 引用时拒绝删除（409）**，而不是替用户把引用摘掉：
    摘掉引用等于悄悄改了别人的 Agent 配置（还不留版本），
    比"删不掉"糟糕得多。要删就先在 Agent 里移除引用。
    """
    skill = get_or_404(db, Skill, skill_id, "Skill")
    referencing = skill_service.find_referencing_agents(db, skill.name)
    if referencing:
        names = "、".join(agent.name for agent in referencing)
        raise AppError(
            ErrorCode.CONFLICT,
            f"技能 {skill.name} 正被 {len(referencing)} 个 Agent 引用（{names}），请先在这些 Agent 里移除它",
            status_code=409,
            details={
                "skill": skill.name,
                "referenced_by": [{"id": agent.id, "name": agent.name} for agent in referencing],
            },
        )

    AuditService(db).record(
        action="skill.delete",
        actor=principal_actor(principal),
        resource=f"skill:{skill.name}",
        decision="allow",
        reason="删除技能",
        detail={"name": skill.name},
    )
    db.delete(skill)
    db.commit()
    return None
