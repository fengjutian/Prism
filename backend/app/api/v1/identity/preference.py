"""个人偏好接口：读写**当前身份自己**的界面设置。

三个端点的身份一律取 `Principal.user_id`（`users.id`，标的是**人**而不是凭据），
因此同一个人用两把密钥登录看到的是同一套偏好，用户也看不到、改不到别人的偏好。

`write:preferences` 所有角色都有（viewer/developer/admin）：它只影响本人界面，
不触碰任何共享数据，因此不构成提权路径。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, get_principal, require_permission
from app.core.security import READ, WRITE_PREFERENCES, Principal
from app.schemas.dto import ErrorEnvelope, PreferenceRead, PreferenceUpdate
from app.services.identity.preferences import PreferenceService

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["preferences"],
    dependencies=[Depends(get_principal)],
)


@router.get("/preferences", response_model=PreferenceRead, responses=_ERRORS)
def read_preferences(
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """读当前身份的偏好。"""
    return PreferenceRead(
        preferences=PreferenceService(db).get_all(principal.user_id),
    )


@router.put("/preferences", response_model=PreferenceRead, responses=_ERRORS)
def write_preferences(
    payload: PreferenceUpdate,
    principal: Principal = Depends(require_permission(WRITE_PREFERENCES)),
    db: Session = Depends(get_db),
):
    """整体合并写入偏好；值为 null 的键表示删除该偏好。

    返回写入后的**完整**偏好表，调用方不必再读一次。
    """
    return PreferenceRead(
        preferences=PreferenceService(db).merge(principal.user_id, payload.preferences),
    )


@router.delete("/preferences/{key}", response_model=PreferenceRead, responses=_ERRORS)
def delete_preference(
    key: str,
    principal: Principal = Depends(require_permission(WRITE_PREFERENCES)),
    db: Session = Depends(get_db),
):
    """删除一个偏好，返回剩余的完整偏好表。删除不存在的键也算成功（幂等）。"""
    service = PreferenceService(db)
    service.delete(principal.user_id, key)
    return PreferenceRead(preferences=service.get_all(principal.user_id))
