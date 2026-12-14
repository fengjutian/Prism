"""浏览器会话的运维接口：看当前有哪些会话、把某个租户的会话断开。

## 为什么这些状态只在内存里

会话租约在进程内（`services/browser/sessions.py`），它描述的是「此刻这台后端活着
几个 Chrome」，不是一个需要持久化的业务实体。多实例部署前必须把它挪到进程外
（见 docs/features/tools/browser-automation.md §11.4），届时这两个接口的实现要跟着换。

## 授权

- 读：`read`——只是看自己租户的会话；
- 关：`write:tools`——关会话等于打断正在跑的浏览任务，属于写操作；
- **跨租户一律 404**，不返回 403：不要让调用方能探测别的租户有没有这个 profile。
"""

from __future__ import annotations

import base64
from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_TOOLS, Principal
from app.core.tenancy import current_tenant
from app.db.session import get_db
from app.services.audit.service import AuditService
from app.services.browser import sessions
from app.services.browser.profiles import browser_enabled

router = APIRouter()


class BrowserScreenshotRead(BaseModel):
    """最近一次截图对应的产物。"""

    artifact_id: str | None = Field(default=None, description="产物 id，可直接走 /artifacts/{id}/download")
    path: str | None = Field(default=None, description="产物里的相对路径")
    size: int | None = Field(default=None, description="字节数")


class BrowserClick(BaseModel):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)


class BrowserSessionRead(BaseModel):
    """一个活着的浏览器会话。"""

    profile: str = Field(description="宿主派生的 profile 名（t-<租户>-a-<Agent>）")
    agent_id: str | None = Field(default=None, description="所属 Agent；空表示共享会话")
    started_at: float = Field(description="启动时间（Unix 秒）")
    uptime_seconds: int = Field(description="已运行秒数")
    idle_seconds: int = Field(description="距上次动作的秒数")
    last_action: str | None = Field(default=None, description="最近一次动作的工具名")
    last_url: str | None = Field(default=None, description="活动标签页的网址")
    last_screenshot: BrowserScreenshotRead | None = Field(default=None, description="最近一次截图产物")


@router.get(
    "/browser/sessions",
    response_model=list[BrowserSessionRead],
    summary="列出当前进程里活着的浏览器会话",
    description=(
        "只返回**当前租户**的会话；这是运维视角的进程内状态，不是历史记录。浏览器功能未启用时返回空列表。"
    ),
)
def list_browser_sessions(
    _principal: Principal = Depends(require_permission(READ)),
) -> list[dict[str, Any]]:
    if not browser_enabled():
        return []
    return sessions.snapshot(current_tenant())


@router.get("/browser/sessions/{profile}/frame", response_class=Response)
async def browser_session_frame(
    profile: str,
    _principal: Principal = Depends(require_permission(WRITE_TOOLS)),
) -> Response:
    headers = {"Cache-Control": "no-store"}
    try:
        if not browser_enabled():
            raise LookupError(profile)
        frame = await sessions.preview_frame(current_tenant(), profile)
    except LookupError as exc:
        raise AppError(ErrorCode.NOT_FOUND, "浏览器会话不存在", status_code=404) from exc
    if not frame:
        return Response(status_code=204, headers=headers)
    headers["X-Browser-Frame"] = sessions.frame_revision(frame)
    headers["Access-Control-Expose-Headers"] = "X-Browser-Frame"
    return Response(base64.b64decode(frame), media_type="image/jpeg", headers=headers)


@router.post("/browser/sessions/{profile}/click")
async def click_browser_session(
    profile: str,
    body: BrowserClick,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    tenant = current_tenant()
    try:
        if not browser_enabled():
            raise LookupError(profile)
        frame = await sessions.preview_frame(tenant, profile, click=(body.revision, body.x, body.y))
    except LookupError as exc:
        raise AppError(ErrorCode.NOT_FOUND, "浏览器会话不存在", status_code=404) from exc
    except TimeoutError as exc:
        raise AppError(ErrorCode.CONFLICT, "浏览器响应超时，请查看当前页面", status_code=409) from exc
    if frame is None:
        raise AppError(ErrorCode.CONFLICT, "当前画面无法点击，请等待下一帧", status_code=409)
    AuditService(db).record(
        action="browser.session.click",
        actor=principal_actor(principal),
        resource=f"browser:{profile}",
        decision="allow",
        reason="用户点击浏览器预览",
        detail={"profile": profile, "tenant": tenant},
    )
    db.commit()
    return {"clicked": True}


@router.delete(
    "/browser/sessions/{profile}",
    summary="断开一个浏览器会话（关连接并杀掉 Chrome）",
    description=(
        "按 profile 名关闭会话。跨租户或不存在一律 404——不要让调用方能探测别的租户。"
        "登录态（profile 目录）留在磁盘上，下次调用会重新打开。"
    ),
)
async def close_browser_session(
    profile: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    tenant = current_tenant()
    if not browser_enabled() or not sessions.owns(tenant, profile):
        raise AppError(ErrorCode.NOT_FOUND, "浏览器会话不存在", status_code=404)

    # 这里等关闭完成：正常情况是一次 CDP close + 杀进程（亚秒级），
    # 有 CLOSE_TIMEOUT_SECONDS 兜底。返回 true 才记账——不能「报成功但没关掉」。
    closed = await sessions.close_session(profile)
    if not closed:
        raise AppError(ErrorCode.NOT_FOUND, "浏览器会话不存在", status_code=404)

    AuditService(db).record(
        action="browser.session.close",
        actor=principal_actor(principal),
        resource=f"browser:{profile}",
        decision="allow",
        reason="运维断开浏览器会话",
        detail={"profile": profile, "tenant": tenant},
    )
    db.commit()
    return {"closed": True, "profile": profile}
