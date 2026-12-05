"""连接器实例：落库的连接、凭证加解密、执行期解析。

## 三个不变量

1. **凭证只存密文**。AAD 绑 ``connector:{租户}:{实例 id}``——把 A 租户的密文搬到
   B 租户同名实例下必须解密失败。加密函数复用 ``services/governance/secrets.py``
   的 ``encrypt_for_aad`` / ``decrypt_for_aad``，不另造一套（换密钥逻辑只有一处）。
2. **作用域决定归属**（docs/features/integrations/connectors.md §4.2）：
   ``personal`` 归一个人，``tenant`` 归整个租户；执行期的解析顺序是
   ``personal → tenant → 报错``，且**实际用了哪个实例必须可归因**。
3. **不新造执行链**。一个实例最终就是一条 ``McpServerSpec``（url + 请求头），
   名字固定为 ``conn:{instance_id}:{kind}``，由 ``resolve_connector_server()``
   在既有的 MCP 执行路径上解析——``tool_definitions`` 与治理链一个字都不改。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.core.security import Principal
from app.core.tenancy import current_tenant
from app.models.entities import Agent, ConnectorInstance, now_utc
from app.services.connectors.catalog import (
    AUTH_NONE,
    AUTH_OAUTH2,
    ConnectorEntry,
    require_entry,
)
from app.services.governance.secrets import decrypt_for_aad, encrypt_for_aad
from app.services.integrations.mcp_servers import McpServerSpec

SCOPE_PERSONAL = "personal"
SCOPE_TENANT = "tenant"
SCOPES = frozenset({SCOPE_PERSONAL, SCOPE_TENANT})

STATUS_CONNECTED = "connected"
STATUS_NEEDS_AUTH = "needs_auth"
STATUS_EXPIRED = "expired"
STATUS_ERROR = "error"

SERVER_PREFIX = "conn:"
# 目录里 auth_kind 的取值 -> 实例上的展示；两者保持一致，不另设枚举
MAX_NAME = 120


def server_name(instance_id: str, kind: str) -> str:
    """连接器实例在 MCP 命名空间里的服务器名。全局唯一（实例 id 是 uuid）。"""
    return f"{SERVER_PREFIX}{instance_id}:{kind}"


def parse_server_name(name: str) -> tuple[str, str] | None:
    """``conn:{id}:{kind}`` -> ``(id, kind)``；不是连接器名就返回 None。

    这是执行路径上唯一的判定入口：**只有**带前缀的名字才会去查实例表，
    其他名字照旧走 env / 受管目录，保证既有 MCP 行为逐字节不变。
    """
    if not name.startswith(SERVER_PREFIX):
        return None
    rest = name[len(SERVER_PREFIX) :]
    instance_id, sep, kind = rest.partition(":")
    if not sep or not instance_id or not kind:
        return None
    return instance_id, kind


def _aad(instance_id: str) -> bytes:
    return f"connector:{current_tenant()}:{instance_id}".encode()


@dataclass(frozen=True)
class ConnectorSpec:
    """解析结果：能直接交给 ``build_client`` 的服务器配置 + 归因信息。"""

    spec: McpServerSpec
    instance_id: str
    scope: str
    owner_user_id: str | None


def _owner_ref(principal: Principal) -> str:
    """个人连接的归属人：优先「人」，没有登录人时退化为凭据 id。

    与 ``Agent.owner_id`` 的口径一致（见 models/entities.py 的注释）：
    API Key 访问没有 ``user_id``，但「是谁」仍然必须可归因，否则个人连接
    在 CLI / API 场景下根本建不出来。
    """
    return principal.user_id or principal.key_id


def _is_admin(principal: Principal) -> bool:
    return principal.platform_admin or principal.role == "admin"


def _visible(instance: ConnectorInstance, principal: Principal) -> bool:
    if _is_admin(principal):
        return True
    if instance.scope == SCOPE_TENANT:
        return True
    return bool(_owner_ref(principal)) and instance.owner_user_id == _owner_ref(principal)


def _writable(instance: ConnectorInstance, principal: Principal) -> bool:
    if _is_admin(principal):
        return True
    if instance.scope == SCOPE_TENANT:
        return instance.created_by == _owner_ref(principal)
    return bool(_owner_ref(principal)) and instance.owner_user_id == _owner_ref(principal)


def require_visible(instance: ConnectorInstance | None, principal: Principal) -> ConnectorInstance:
    """不可见一律 404（不返回 403，避免探测某个实例是否存在）。"""
    if instance is None or not _visible(instance, principal):
        raise AppError(ErrorCode.NOT_FOUND, "连接器实例不存在", status_code=404)
    return instance


def require_writable(instance: ConnectorInstance, principal: Principal) -> ConnectorInstance:
    if not _writable(instance, principal):
        raise AppError(
            ErrorCode.PERMISSION_DENIED,
            "共享连接只能由创建者或租户管理员修改",
            status_code=403,
        )
    return instance


def encrypt_credentials(instance_id: str, credentials: dict[str, str]) -> str:
    return encrypt_for_aad(json.dumps(credentials, sort_keys=True), _aad(instance_id))


def decrypt_credentials(instance: ConnectorInstance) -> dict[str, str]:
    if not instance.credentials_ct:
        return {}
    raw = decrypt_for_aad(instance.credentials_ct, _aad(instance.id), label="连接器凭证")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:  # 密文能解开但内容坏了：属于数据损坏，不是用户错误
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {instance.name} 的凭证内容已损坏",
            status_code=500,
        ) from exc
    if not isinstance(parsed, dict):
        raise AppError(
            ErrorCode.INTERNAL_ERROR, f"连接器 {instance.name} 的凭证格式已损坏", status_code=500
        )
    return {str(key): str(value) for key, value in parsed.items()}


def _validate_credentials(entry: ConnectorEntry, credentials: dict[str, str]) -> dict[str, str]:
    if entry.auth_kind == AUTH_OAUTH2:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "OAuth 授权尚未启用（P1）：该连接器暂时不能创建",
            status_code=422,
        )
    if entry.auth_kind == AUTH_NONE:
        return {}
    cleaned: dict[str, str] = {}
    for field in entry.credential_fields:
        value = str(credentials.get(field.key) or "").strip()
        if not value and field.required:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"缺少凭证字段 {field.key}",
                status_code=422,
            )
        if value:
            cleaned[field.key] = value
    if not cleaned:
        raise AppError(ErrorCode.VALIDATION_ERROR, "该连接器需要凭证", status_code=422)
    return cleaned


def build_spec(instance: ConnectorInstance, entry: ConnectorEntry) -> McpServerSpec:
    """把实例装配成一条 MCP 服务器配置（请求头里是**明文**凭证）。

    返回的对象只在执行期短暂存在：不要写日志、不要回传给前端。
    """
    headers: dict[str, str] = {}
    if entry.header_name:
        credentials = decrypt_credentials(instance)
        token = str(credentials.get("token") or next(iter(credentials.values()), ""))
        if not token:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"连接器 {instance.name} 没有可用凭证，需要重新授权",
                status_code=400,
            )
        headers[entry.header_name] = f"{entry.header_prefix}{token}"
    return McpServerSpec(
        name=server_name(instance.id, instance.kind),
        description=entry.display_name(),
        command="",
        url=entry.mcp_url,
        headers=headers,
    )


class ConnectorService:
    """实例的增删改查。权限判定集中在 ``require_visible`` / ``require_writable``。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    def list(self, principal: Principal, *, scope: str | None = None) -> list[ConnectorInstance]:
        stmt = select(ConnectorInstance).order_by(ConnectorInstance.created_at.desc())
        rows = list(self._db.scalars(stmt).all())
        visible = [row for row in rows if _visible(row, principal)]
        if scope:
            visible = [row for row in visible if row.scope == scope]
        return visible

    def get(self, instance_id: str) -> ConnectorInstance | None:
        return self._db.get(ConnectorInstance, instance_id)

    def get_visible(self, instance_id: str, principal: Principal) -> ConnectorInstance:
        return require_visible(self.get(instance_id), principal)

    def create(
        self,
        principal: Principal,
        *,
        kind: str,
        name: str,
        scope: str = SCOPE_PERSONAL,
        credentials: dict[str, str] | None = None,
    ) -> ConnectorInstance:
        entry = require_entry(kind)
        if scope not in SCOPES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, f"scope 只能是 {sorted(SCOPES)}", status_code=422
            )
        if scope == SCOPE_TENANT and not _is_admin(principal):
            raise AppError(
                ErrorCode.PERMISSION_DENIED,
                "只有租户管理员可以创建共享连接",
                status_code=403,
            )

        cleaned_name = (name or "").strip() or entry.kind
        if len(cleaned_name) > MAX_NAME:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, f"名称最长 {MAX_NAME} 个字符", status_code=422
            )

        instance = ConnectorInstance(
            scope=scope,
            owner_user_id=_owner_ref(principal) if scope == SCOPE_PERSONAL else None,
            created_by=_owner_ref(principal),
            kind=entry.kind,
            name=cleaned_name,
            auth_kind=entry.auth_kind,
            status=STATUS_CONNECTED,
            scopes=[],
        )
        # 凭证校验不需要 id，先做；重复名会在 flush 时就撞唯一约束，所以
        # flush 必须和 commit 在同一个 try 里，否则会漏成 500。
        credentials = _validate_credentials(entry, credentials or {})
        self._db.add(instance)
        try:
            self._db.flush()
            instance.credentials_ct = encrypt_credentials(instance.id, credentials)
            self._db.commit()
        except IntegrityError as exc:
            self._db.rollback()
            raise AppError(
                ErrorCode.CONFLICT,
                f"连接器名称 {cleaned_name!r} 已存在",
                status_code=409,
            ) from exc
        self._db.refresh(instance)
        return instance

    def update(
        self,
        instance: ConnectorInstance,
        principal: Principal,
        *,
        name: str | None = None,
        credentials: dict[str, str] | None = None,
    ) -> ConnectorInstance:
        require_writable(instance, principal)
        if name is not None:
            cleaned = name.strip()
            if not cleaned:
                raise AppError(ErrorCode.VALIDATION_ERROR, "名称不能为空", status_code=422)
            if len(cleaned) > MAX_NAME:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR, f"名称最长 {MAX_NAME} 个字符", status_code=422
                )
            instance.name = cleaned
        if credentials is not None:
            entry = require_entry(instance.kind)
            cleaned_credentials = _validate_credentials(entry, credentials)
            instance.credentials_ct = encrypt_credentials(instance.id, cleaned_credentials)
            instance.status = STATUS_CONNECTED
        instance.updated_at = now_utc()
        try:
            self._db.commit()
        except IntegrityError as exc:
            self._db.rollback()
            raise AppError(ErrorCode.CONFLICT, "连接器名称已存在", status_code=409) from exc
        self._db.refresh(instance)
        return instance

    def delete(self, instance: ConnectorInstance, principal: Principal) -> None:
        require_writable(instance, principal)
        self._db.delete(instance)
        self._db.commit()

    def mark(
        self,
        instance: ConnectorInstance,
        *,
        status: str,
        expires_at=None,
    ) -> ConnectorInstance:
        instance.status = status
        instance.last_checked_at = now_utc()
        if expires_at is not None:
            instance.expires_at = expires_at
        self._db.commit()
        self._db.refresh(instance)
        return instance

    def spec(self, instance: ConnectorInstance) -> McpServerSpec:
        return build_spec(instance, require_entry(instance.kind))


def _actor_ids(principal: Principal | None) -> set[str]:
    if principal is None:
        return set()
    return {value for value in (principal.user_id, principal.key_id) if value}


def resolve_connector_server(db: Session, name: str, *, agent_id: str | None = None) -> ConnectorSpec | None:
    """执行期解析：``conn:{id}:{kind}`` -> 可直接连的服务器配置。

    返回 None 表示「这个名字不是连接器」，调用方应回落到既有的 env / 受管目录解析。
    是连接器但不可用时**抛 AppError**——不能静默当成「服务器不存在」，
    否则用户只会看到「MCP 服务器未声明」这种没法排查的错误。

    解析顺序（docs §4.2）：``personal``（当前人，或 Agent 所有者）→ ``tenant``。
    """
    parsed = parse_server_name(name)
    if parsed is None:
        return None
    instance_id, kind = parsed
    instance = db.get(ConnectorInstance, instance_id)
    if instance is None or instance.kind != kind:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "连接器实例不存在（可能已被断开）",
            status_code=404,
        )
    entry = require_entry(instance.kind)

    principal = principal_var.get()
    actor_ids = _actor_ids(principal)
    owner = instance.owner_user_id

    if instance.scope == SCOPE_PERSONAL:
        allowed = bool(owner) and owner in actor_ids
        if not allowed and owner and agent_id:
            agent = db.get(Agent, agent_id)
            # cron / 团队运行没有当前人：按 Agent 所有者解析（文档 §4.2 规则 2）
            allowed = bool(agent is not None and agent.owner_id == owner)
        if not allowed:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"连接器 {instance.name} 是个人连接，当前运行没有它的授权",
                status_code=403,
            )

    spec = build_spec(instance, entry)
    return ConnectorSpec(
        spec=spec,
        instance_id=instance.id,
        scope=instance.scope,
        owner_user_id=instance.owner_user_id,
    )
