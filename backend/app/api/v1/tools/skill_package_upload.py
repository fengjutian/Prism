"""技能包上传到 SkillHub（multipart）。

单独成一个模块的原因和 `knowledge_upload.py` 一样：`UploadFile` / `File(...)`
会让 FastAPI 在**注册路由时**就要求 `python-multipart`。把它留在
`skill_package_routes.py` 里，一次依赖未同步的升级会让整个应用起不来——
代价与「上传功能不可用」完全不成比例。

所以这里按依赖是否存在，在 `main.py` 里二选一注册：

- 装了 `python-multipart` → 真正的上传路由；
- 没装 → 一个明确返回 501 的占位路由，其余接口不受影响。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_SKILLS, Principal
from app.db.session import get_db
from app.schemas.dto import ErrorEnvelope, SkillHubEntryRead
from app.services.audit.service import AuditService
from app.services.skills_catalog import skill_package as skill_package_service

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    409: {"model": ErrorEnvelope, "description": "已存在同名技能包"},
    413: {"model": ErrorEnvelope, "description": "包太大"},
    422: {"model": ErrorEnvelope, "description": "包不合法"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["skill-packages"],
    dependencies=[Depends(get_principal)],
)

unavailable_router = APIRouter(
    prefix="/api/v1",
    tags=["skill-packages"],
    dependencies=[Depends(get_principal)],
)


@router.post(
    "/skill-hub/upload",
    response_model=SkillHubEntryRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def upload_skill_package(
    file: UploadFile = File(...),
    principal: Principal = Depends(require_permission(WRITE_SKILLS)),
    db: Session = Depends(get_db),
):
    """上传一个 zip 技能包到 SkillHub。

    包根目录或它的一层子目录里要有 `SKILL.md`；其余文件是资源文件
    （模板、示例、图表等），后缀走白名单，**可执行文件一律拒绝**。

    上传只是**进了市场**，技能还不会被装进任何租户——安装是另一次操作。
    """
    data = await file.read()
    entry = skill_package_service.publish_package(data, file.filename or "")
    AuditService(db).record(
        action="skill.hub.publish",
        actor=principal_actor(principal),
        resource=f"skill_hub:{entry.id}",
        decision="allow",
        reason="上传技能包到 SkillHub",
        detail={"entry": entry.id, "skill": entry.name},
    )
    db.commit()
    return SkillHubEntryRead(
        id=entry.id,
        name=entry.name,
        description=entry.description,
        resources=list(entry.resource_files),
        installed=False,
    )


@unavailable_router.post(
    "/skill-hub/upload",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
async def upload_skill_package_unavailable(
    _principal: Principal = Depends(require_permission(WRITE_SKILLS)),
):
    """依赖缺失时的占位：明确告诉调用方缺什么。"""
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "服务端未安装 python-multipart，无法上传技能包（pip install -r requirements.txt 修复）",
        status_code=501,
    )
