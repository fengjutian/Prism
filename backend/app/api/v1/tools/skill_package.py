"""技能包（整包资源）与 SkillHub 市场的接口。

**信任边界**（理由见 `app/services/skills_catalog/skill_package.py` 的模块说明）：

- 技能 = 提示词文本 + 静态资源，**不是可执行代码**，所以安装/卸载/上传用
  租户级权限 `write:skills` 就够了——它和「租户管理员能编辑技能正文」是同一
  信任级别。插件市场那套平台超管的门**不适用**在这里。
- 浏览 hub（列表、详情）只要 `read`。

**上传端点不在这个模块里**：`UploadFile` / `File(...)` 会让 FastAPI 在
**注册路由时**就要求 `python-multipart`，缺依赖会让整个应用起不来——代价与
「上传功能不可用」完全不成比例。上传端点单独放在 `skill_package_upload.py`，
由 `main.py` 按依赖是否存在二选一注册（见 `knowledge_upload.py` 的做法）。

路由顺序：`/skill-hub/upload` 必须排在 `/skill-hub/{entry_id}` 之前，
否则 `POST /skill-hub/upload` 会被当成 `entry_id="upload"`。上传路由在另一个
模块里、由 `main.py` 单独注册，所以这里还要防一手：把所有 hub 路由放到
**具体的 install 路径之后**、通配的 `{entry_id}` 之前。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_SKILLS, Principal
from app.db.session import get_db
from app.models.entities import Skill
from app.schemas.dto import (
    ErrorEnvelope,
    Page,
    SkillHubEntryRead,
    SkillPackageRead,
)
from app.services.audit.service import AuditService
from app.services.skills_catalog import skill_package as skill_package_service
from app.services.skills_catalog import skillhub_online
from app.services.skills_catalog import skills as skill_service

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "资源冲突"},
    413: {"model": ErrorEnvelope, "description": "包太大"},
    422: {"model": ErrorEnvelope, "description": "包不合法"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["skill-packages"],
    dependencies=[Depends(get_principal)],
)


class OnlineInstall(BaseModel):
    slug: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
    version: str = Field(pattern=r"^[0-9][a-zA-Z0-9.+-]{0,63}$")


@router.get("/skillhub-online", response_model=skillhub_online.Catalog)
async def online_skills(
    q: str = Query("", max_length=100),
    page: int = Query(1, ge=1, le=10000),
    _principal: Principal = Depends(require_permission(READ)),
):
    return await skillhub_online.search(q.strip(), page)


@router.post("/skillhub-online/install", response_model=SkillPackageRead, status_code=201)
async def install_online_skill(
    payload: OnlineInstall,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    archive = await skillhub_online.download(payload.slug, payload.version)
    entry_id = f"skillhub-cn:{payload.slug}:{payload.version}"
    skill = skill_package_service.install_online_zip(db, archive, entry_id)
    AuditService(db).record(
        action="skill.package.install",
        actor=principal_actor(principal),
        resource=f"skill:{skill.name}",
        decision="allow",
        reason="从 SkillHub.cn 安装技能包",
        detail={"entry": entry_id},
    )
    db.commit()
    db.refresh(skill)
    return _package_read(skill)


def _hub_entry_read(entry: skill_package_service.HubEntry, installed: bool) -> SkillHubEntryRead:
    return SkillHubEntryRead(
        id=entry.id,
        name=entry.name,
        description=entry.description,
        resources=list(entry.resource_files),
        installed=installed,
    )


@router.get("/skill-hub", response_model=Page[SkillHubEntryRead])
def list_skill_hub(
    q: str = Query("", description="关键词，匹配条目 id / 技能名 / 描述 / 资源文件名"),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出 SkillHub 条目。只读——看市场不需要写权限。"""
    entries = skill_package_service.list_hub_entries(query=q)
    installed_ids = skill_package_service.installed_entry_ids(db)
    total = len(entries)
    page = entries[offset : offset + limit]
    return Page[SkillHubEntryRead](
        items=[_hub_entry_read(entry, entry.id in installed_ids) for entry in page],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/skill-hub/{entry_id}", response_model=SkillHubEntryRead, responses=_ERRORS)
def get_skill_hub_entry(
    entry_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """SkillHub 条目详情：技能名、描述与资源文件清单。"""
    entry = skill_package_service.find_hub_entry(entry_id)
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有技能包 {entry_id}", status_code=404)
    installed = entry.id in skill_package_service.installed_entry_ids(db)
    return _hub_entry_read(entry, installed)


@router.delete(
    "/skill-hub/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_skill_hub_entry(
    entry_id: str,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    """从 SkillHub 删掉一个条目（目录与里面的资源一起删）。"""
    skill_package_service.delete_hub_entry(entry_id)
    AuditService(db).record(
        action="skill.hub.delete",
        actor=principal_actor(principal),
        resource=f"skill_hub:{entry_id}",
        decision="allow",
        reason="从 SkillHub 删除技能包",
        detail={"entry": entry_id},
    )
    db.commit()


@router.post(
    "/skill-hub/{entry_id}/install",
    response_model=SkillPackageRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def install_skill_package(
    entry_id: str,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    """把 SkillHub 条目装进**当前租户**。

    同名技能已存在时返回 409，**不静默覆盖**——覆盖掉的是用户可能已经改过
    正文的技能。
    """
    entry = skill_package_service.find_hub_entry(entry_id)
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有技能包 {entry_id}", status_code=404)

    skill = skill_package_service.install_package(db, entry)
    AuditService(db).record(
        action="skill.package.install",
        actor=principal_actor(principal),
        resource=f"skill:{skill.name}",
        decision="allow",
        reason="从 SkillHub 安装技能包",
        detail={
            "entry": entry_id,
            "skill": skill.name,
            "resources": len(skill_package_service.installed_resource_files(skill)),
        },
    )
    db.commit()
    db.refresh(skill)
    return _package_read(skill)


def _package_read(skill: Skill) -> SkillPackageRead:
    return SkillPackageRead(
        id=skill.id,
        name=skill.name,
        description=skill.description,
        instructions=skill.instructions,
        enabled=skill.enabled,
        package_source=skill.package_source,
        package_dir=skill.package_dir,
        resources=skill_package_service.installed_resource_files(skill),
        created_at=skill.created_at,
        updated_at=skill.updated_at,
    )


@router.get("/skill-packages", response_model=Page[SkillPackageRead])
def list_skill_packages(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出当前租户里**从包装的**技能（手工建的技能不在其中）。

    只认 `hub:` 来源：**内置技能**（`builtin:`）不是从市场装的包，
    不该出现在这里——它没有资源目录、没有市场条目，也没法从这里卸载。
    """
    total = count_rows(db, Skill, Skill.package_source.like("hub:%"))
    items = db.scalars(
        select(Skill).where(Skill.package_source.like("hub:%")).order_by(Skill.name).limit(limit).offset(offset)
    ).all()
    return Page[SkillPackageRead](
        items=[_package_read(skill) for skill in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/skill-packages/{skill_name}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def uninstall_skill_package(
    skill_name: str,
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    """卸载一个已安装的技能包：删技能记录 + 删资源目录。

    **被 Agent 引用时拒绝（409）**，理由与 `DELETE /skills/{id}` 一样：
    悄悄摘掉别人的引用比"删不掉"糟糕得多。

    **只卸市场装的包**：内置技能（`builtin:`）不是包，删了会在下次启动被重新播种。
    """
    skill = db.scalar(select(Skill).where(Skill.name == skill_name))
    if skill is None:
        raise AppError(ErrorCode.NOT_FOUND, f"没有名为 {skill_name} 的技能", status_code=404)
    if not skill.package_source.startswith("hub:"):
        raise AppError(
            ErrorCode.CONFLICT,
            f"技能 {skill_name} 不是从市场安装的技能包，不能在这里卸载",
            status_code=409,
            details={"skill": skill_name, "package_source": skill.package_source},
        )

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
        action="skill.package.uninstall",
        actor=principal_actor(principal),
        resource=f"skill:{skill.name}",
        decision="allow",
        reason="卸载技能包",
        detail={"skill": skill.name, "package_source": skill.package_source},
    )
    # 必须在 commit 之前把路径取出来：commit 之后实例被 detach，
    # 再访问属性会抛 DetachedInstanceError。
    package_dir = skill.package_dir
    db.delete(skill)
    db.commit()
    # 记录已经没了，再删资源目录：万一删失败，也只是留下垃圾文件，
    # 而不是留下一条指向空目录的技能记录。
    skill_package_service.remove_package_files(package_dir)
