"""首启向导：把「第一次启动怎么进台」变成一条可走的路。

## 现状的问题

平台此前只有「bootstrap admin key」这一条路：`main.py` 启动时生成一把
`oak_...` 密钥**打印到日志**里。日志会进采集系统、会进备份、会被翻——
凭据躺在日志里不是好设计。

另一条路是 `BOOTSTRAP_ADMIN_PASSWORD`，但它**默认是 `admin`**——
平台出厂就带着一个公开的默认口令。

## 这两个端点解决什么

- `GET /setup/status`：告诉前端「系统初始化了没有」「当前口令是不是默认的」，
  **免认证**（否则没登录就没法知道该不该进向导）；
- `POST /setup/admin`：把初始管理员的账号密码**当场设掉**，返回一个会话，
  让人直接登进去。**只在未初始化时可调用**。

## ⚠️ 免认证端点的边界

`POST /setup/admin` 不走 `get_principal`——它必须能在「还没有任何凭据」时调用。
这意味着一旦它在校验上松了，就是**未授权提权**。所以：

- 端点**仅当未初始化时可调用**，已初始化 → **409**；
- 本 router **不挂** `dependencies=[Depends(get_principal)]`
  （有些 router 是 router 级挂依赖的，新 router 别复制那个模式）；
- 弱密码被拒（≥8 位，与 `services/identity/password_auth.py` 同一套校验）；
- 成功也要**写审计**：谁在什么时候把初始管理员设成了谁。

「已初始化」的判据：**存在 admin Membership**——
与 `services/identity/password_auth.py` 里 bootstrap 的判定保持一致。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.secret_files import resolve_bootstrap_admin_password
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.result import affected_rows
from app.models.entities import Tenant
from app.schemas.dto import ErrorEnvelope, PasswordLoginResult
from app.services.audit.service import AuditService
from app.services.identity.password_auth import PasswordAuthService

_ERRORS: ResponsesSpec = {
    409: {"model": ErrorEnvelope, "description": "系统已初始化"},
    422: {"model": ErrorEnvelope, "description": "用户名或密码不合法"},
}

# ⚠️ 这个 router **故意不挂** `dependencies=[Depends(get_principal)]`：
# 首启时系统里还没有任何凭据，向导必须能在「没有凭据」时走通。
# 因此鉴权由端点自己严格条件化（见模块说明）。
router = APIRouter(prefix="/api/v1", tags=["setup"])


class SetupStatusRead(BaseModel):
    """系统初始化状态。"""

    initialized: bool
    # 当前口令是不是出厂默认（admin）。为真时前端应强制改密。
    bootstrap_password_is_default: bool
    auth_enabled: bool
    app_name: str
    # 密码登录是否可用（BOOTSTRAP_ADMIN_PASSWORD 配了、或向导已跑过）。
    password_login_available: bool


class SetupAdminWrite(BaseModel):
    """设置初始管理员。"""

    username: str = Field(default="admin", min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=200)


@router.get("/setup/status", response_model=SetupStatusRead, responses=_ERRORS)
def read_setup_status(db: Session = Depends(get_db)):
    """系统初始化了没有？**免认证**——没登录也要能问。

    `bootstrap_password_is_default` 为真表示当前口令还是出厂默认，
    前端据此强制改密。
    """
    service = PasswordAuthService(db)
    initialized = service.is_initialized()
    # 口令可能来自环境变量，也可能来自挂载的 secret 文件（见 core/secret_files.py）。
    # 这里如实解析：解析失败会 500，那正是「secret 挂错了」该有的表现。
    bootstrap_password = resolve_bootstrap_admin_password()
    configured = bool(bootstrap_password)
    return SetupStatusRead(
        initialized=initialized,
        bootstrap_password_is_default=bool(configured and bootstrap_password == "admin"),
        auth_enabled=bool(settings.auth_enabled),
        app_name=settings.app_name,
        password_login_available=initialized or configured,
    )


@router.post(
    "/setup/admin",
    response_model=PasswordLoginResult,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_initial_admin(
    payload: SetupAdminWrite,
    db: Session = Depends(get_db),
):
    """设置初始管理员，并直接返回一个可用的会话。

    ⚠️ **仅当未初始化时可调用**；已初始化 → **409**。
    这是免认证端点，「已初始化」的判定必须严丝合缝——
    少判一次就是未授权提权。
    """
    # A write before checking membership serializes concurrent setup requests.
    # SQLite locks the writer; server databases lock the default tenant row.
    locked = db.execute(update(Tenant).where(Tenant.id == DEFAULT_TENANT).values(updated_at=Tenant.updated_at))
    if affected_rows(locked) != 1:
        raise AppError(ErrorCode.INTERNAL_ERROR, "服务器尚未完成启动，请稍后重试", status_code=503)
    service = PasswordAuthService(db)
    if service.is_initialized():
        raise AppError(
            ErrorCode.CONFLICT,
            "系统已初始化，不能再设置初始管理员",
            status_code=409,
        )

    token = set_tenant(DEFAULT_TENANT)
    try:
        raw, session, user = service.create_initial_admin(
            username=payload.username,
            password=payload.password,
        )
        AuditService(db).record(
            action="setup.admin_created",
            actor=f"setup:{user.subject}",
            resource=f"user:{user.subject}",
            decision="allow",
            reason="首启向导设置初始管理员",
            detail={"user_id": user.id, "session_id": session.id},
        )
        db.commit()
    finally:
        reset_tenant(token)

    return PasswordLoginResult(
        access_token=raw,
        token_type="bearer",
        expires_at=session.expires_at,
    )
