"""对端（inbound）为每条连接准备的**本实例身份**。

§4.4 的核心：不要为 Bridge 发明第二套权限模型。做法是给每条连接一个
普通的「人 + 一把 developer 密钥」：

- `User.subject = bridge:<connection_id>`，租户内唯一；
- 密钥名同为 `bridge:<connection_id>`，角色 `developer`——刚好够
  「读 Agent / 读会话 / 发消息」，不够改治理、改凭据；
- 隧道派发时把这把密钥的**明文**放进请求头 `Authorization`，于是既有的
  RBAC / ABAC / 审计 / 配额全部自动生效，与人类请求走同一条路。

明文只活在这条 WS 连接的内存里：进程重启或断线后重新握手会**先删旧行再建新行**，
所以「断开连接」等价于「停用这把密钥」，比发一把能看全租户的 key 干净。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import ROLES
from app.models.entities import ApiKey, User
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.users import AUTH_SOURCE_LOCAL, UserService

BRIDGE_SUBJECT_PREFIX = "bridge:"
BRIDGE_KEY_ROLE = "developer"


def connection_subject(connection_id: str) -> str:
    return f"{BRIDGE_SUBJECT_PREFIX}{connection_id}"


def connection_key_name(connection_id: str) -> str:
    return f"bridge:{connection_id}"


def _purge_keys(db: Session, connection_id: str) -> None:
    """删掉这条连接之前签发的密钥（同名）。

    **必须删而不是停用**：`api_keys.name` 是全局唯一，留着停用行会让下一次
    握手永远撞 409。删掉是安全的——审计里只存 `key:<id>` 字符串，不建外键。
    """
    name = connection_key_name(connection_id)
    for record in db.scalars(select(ApiKey).where(ApiKey.name == name)).all():
        db.delete(record)
    db.flush()


def ensure_identity(db: Session, *, connection_id: str, display_name: str = "") -> tuple[User, str]:
    """取（或建）这条连接的身份与密钥明文。返回 `(user, raw_key)`。"""
    if BRIDGE_KEY_ROLE not in ROLES:  # pragma: no cover - 防御性断言
        raise RuntimeError("developer 角色不存在，Bridge 无法建立连接身份")
    _purge_keys(db, connection_id)
    user = UserService(db).get_or_create(
        subject=connection_subject(connection_id),
        display_name=display_name or f"Bridge {connection_id}",
        auth_source=AUTH_SOURCE_LOCAL,
    )
    record, raw = ApiKeyService(db).create(
        name=connection_key_name(connection_id),
        role=BRIDGE_KEY_ROLE,
        user_id=user.id,
    )
    return user, raw


def disable_identity(db: Session, *, connection_id: str) -> None:
    """断开连接时回收身份：删密钥、保留用户（审计与偏好还引用它）。"""
    _purge_keys(db, connection_id)
    db.commit()
