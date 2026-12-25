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
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode, urlparse

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.core.security import Principal
from app.core.tenancy import current_tenant
from app.models.entities import Agent, ConnectorInstance, now_utc
from app.services.connectors import oauth
from app.services.connectors.catalog import (
    AUTH_NONE,
    AUTH_OAUTH2,
    ConnectorEntry,
    require_entry,
)
from app.services.connectors.hosted import HOSTED_COMMAND_PREFIX, get_hosted_adapter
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


MAX_ALLOWED = 200


def clean_names(values: list[str] | None, *, label: str) -> list[str]:
    """去空白、去重、限长。空列表表示「不限制」。"""
    if not values:
        return []
    cleaned: list[str] = []
    for value in values:
        text = str(value).strip()
        if not text or text in cleaned:
            continue
        if len(text) > 120:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"{label}里的名称最长 120 个字符", status_code=422)
        cleaned.append(text)
    if len(cleaned) > MAX_ALLOWED:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"{label}最多 {MAX_ALLOWED} 项", status_code=422)
    return cleaned


def filter_tools(instance: ConnectorInstance, remote_tools):
    """按 ``allowed_tools`` 过滤远程工具；空名单 = 全放行。"""
    allowed = set(instance.allowed_tools or [])
    if not allowed:
        return list(remote_tools)
    return [tool for tool in remote_tools if tool.name in allowed]


def agent_allowed(instance: ConnectorInstance, agent_id: str | None) -> bool:
    """``allowed_agent_ids`` 为空表示不限制；非空时必须是名单内的 Agent。"""
    allowed = set(instance.allowed_agent_ids or [])
    if not allowed:
        return True
    return bool(agent_id) and agent_id in allowed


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
            ErrorCode.FORBIDDEN,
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
        raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器 {instance.name} 的凭证格式已损坏", status_code=500)
    return {str(key): str(value) for key, value in parsed.items()}


def _validate_credentials(entry: ConnectorEntry, credentials: dict[str, str]) -> dict[str, str]:
    if entry.auth_kind == AUTH_OAUTH2:
        # OAuth 连接器创建时还没有令牌：令牌由回调写入（见 oauth.py）。
        return {}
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


def _token_from_credentials(entry: ConnectorEntry, credentials: dict[str, str]) -> str:
    """取令牌：目录指定了字段就用它，否则优先 ``token``，再否则取第一个字段。"""
    if entry.token_credential:
        return str(credentials.get(entry.token_credential) or "")
    return str(credentials.get("token") or next(iter(credentials.values()), ""))


def _append_query(url: str, params: dict[str, str]) -> str:
    """往地址上追加 query 参数；地址已经有 query 就用 ``&`` 接。"""
    if not params:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{urlencode(params)}"


def _host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    """主机名是否落在目录声明的白名单里（精确匹配或子域）。"""
    target = host.lower().rstrip(".")
    return any(target == item or target.endswith(f".{item}") for item in allowed)


def _render_endpoint(entry: ConnectorEntry, credentials: dict[str, str]) -> str:
    """算出这个实例实际要连的 MCP 端点。

    目录给固定地址（``mcp_url``）就直接用；给模板（``mcp_url_template``）就按凭证
    里的字段填进去——用于「厂商按用户/企业签发端点」的服务（钉钉 MCP 广场）。

    模板条目必须在目录里声明 ``allowed_hosts``，渲染结果的主机要落在白名单内：
    否则用户可以把 MCP 请求打到任意地址（SSRF）。主机名不允许是占位符——
    那样白名单就绕过去了。
    """
    if not entry.mcp_url_template:
        return entry.mcp_url
    template = entry.mcp_url_template
    values = {
        field.key: str(credentials.get(field.key) or "").strip()
        for field in entry.credential_fields
        if str(credentials.get(field.key) or "").strip()
    }
    used = sorted(set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", template)))
    missing = [name for name in used if not values.get(name)]
    if missing:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"连接器 {entry.kind} 缺少端点参数：{'、'.join(missing)}",
            status_code=422,
        )
    try:
        url = template.format_map(values)
    except (KeyError, IndexError, ValueError):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"连接器 {entry.kind} 的端点模板无法渲染",
            status_code=422,
        ) from None
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"连接器 {entry.kind} 的端点不是 http(s) 绝对地址",
            status_code=422,
        )
    if parsed.username or parsed.password or parsed.fragment:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"连接器 {entry.kind} 的端点不允许包含用户名、密码或片段",
            status_code=422,
        )
    if not _host_allowed(parsed.hostname, entry.allowed_hosts):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"连接器 {entry.kind} 的端点主机不在允许列表里：{parsed.hostname}",
            status_code=422,
        )
    if ".." in parsed.path:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"连接器 {entry.kind} 的端点路径不合法",
            status_code=422,
        )
    return url


def build_spec(
    instance: ConnectorInstance, entry: ConnectorEntry, *, access_token: str | None = None
) -> McpServerSpec:
    """把实例装配成一条 MCP 服务器配置（请求头里是**明文**凭证）。

    ``access_token`` 由调用方（需要先刷新时）传入；不传就从密文里读。
    返回的对象只在执行期短暂存在：不要写日志、不要回传给前端。
    """
    if entry.hosted:
        if get_hosted_adapter(entry.kind) is None:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"托管连接器适配器未注册：{entry.kind}",
                status_code=503,
            )
        return McpServerSpec(
            name=server_name(instance.id, instance.kind),
            description=entry.display_name(),
            command=f"{HOSTED_COMMAND_PREFIX}{entry.kind}",
            env=decrypt_credentials(instance),
        )

    headers: dict[str, str] = {}
    credentials = decrypt_credentials(instance)
    url = _render_endpoint(entry, credentials)
    if entry.header_name or entry.token_query_param:
        token = access_token
        if token is None:
            token = _token_from_credentials(entry, credentials)
        if not token:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"连接器 {instance.name} 没有可用凭证，需要重新授权",
                status_code=400,
            )
        if entry.header_name:
            headers[entry.header_name] = f"{entry.header_prefix}{token}"
        if entry.token_query_param:
            # 少数厂商把令牌放在 query（如滴滴 key=...）。
            url = _append_query(url, {entry.token_query_param: token})
    if entry.query_params_from_credentials:
        # 其余凭证字段进 query（如乐享的 company_from）。
        params = {
            param: str(credentials.get(field_key) or "")
            for param, field_key in entry.query_params_from_credentials
        }
        url = _append_query(url, {key: value for key, value in params.items() if value})
    headers.update(dict(entry.extra_headers))
    return McpServerSpec(
        name=server_name(instance.id, instance.kind),
        description=entry.display_name(),
        command="",
        url=url,
        headers=headers,
    )


def token_expired(instance: ConnectorInstance, *, skew_seconds: int = 60) -> bool:
    """令牌是否已过期（或即将过期）。没有 expires_at 的令牌按「不过期」处理。"""
    credentials = decrypt_credentials(instance)
    raw = credentials.get("expires_at")
    if not raw:
        return False
    try:
        expires_at = int(raw)
    except ValueError:
        return True
    return expires_at - skew_seconds <= int(time.time())


async def ensure_access_token(db: Session, instance: ConnectorInstance) -> str:
    """拿一个可用的 access token：过期就用 refresh_token 换，换不到就要求重新授权。"""
    credentials = decrypt_credentials(instance)
    token = str(credentials.get("token") or "")
    if token and not token_expired(instance):
        return token

    refresh = str(credentials.get("refresh_token") or "")
    if not refresh:
        instance.status = STATUS_NEEDS_AUTH
        db.commit()
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            f"连接器 {instance.name} 的授权已过期，需要重新授权",
            status_code=401,
        )

    client = await oauth.resolve_client(instance.kind)
    tokens = await oauth.refresh_access_token(client, refresh_token=refresh)
    save_tokens(db, instance, tokens)
    return tokens["token"]


def save_tokens(db: Session, instance: ConnectorInstance, tokens: dict[str, str]) -> ConnectorInstance:
    """写入新令牌（加密），并把实例标记为已连接。"""
    instance.credentials_ct = encrypt_credentials(instance.id, tokens)
    instance.status = STATUS_CONNECTED
    instance.last_checked_at = now_utc()
    raw_expiry = tokens.get("expires_at")
    instance.expires_at = datetime.fromtimestamp(int(raw_expiry), tz=UTC) if raw_expiry else None
    db.commit()
    db.refresh(instance)
    return instance


class ConnectorService:
    """实例的增删改查。权限判定集中在 ``require_visible`` / ``require_writable``。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_instances(self, principal: Principal, *, scope: str | None = None) -> list[ConnectorInstance]:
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
        allowed_tools: list[str] | None = None,
        allowed_agent_ids: list[str] | None = None,
    ) -> ConnectorInstance:
        entry = require_entry(kind)
        if scope not in SCOPES:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"scope 只能是 {sorted(SCOPES)}", status_code=422)
        if scope == SCOPE_TENANT and not _is_admin(principal):
            raise AppError(
                ErrorCode.FORBIDDEN,
                "只有租户管理员可以创建共享连接",
                status_code=403,
            )

        cleaned_name = (name or "").strip() or entry.kind
        if len(cleaned_name) > MAX_NAME:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"名称最长 {MAX_NAME} 个字符", status_code=422)

        instance = ConnectorInstance(
            scope=scope,
            owner_user_id=_owner_ref(principal) if scope == SCOPE_PERSONAL else None,
            created_by=_owner_ref(principal),
            kind=entry.kind,
            name=cleaned_name,
            auth_kind=entry.auth_kind,
            # OAuth 连接器建出来是「待授权」，令牌由回调写入（见 oauth.py）
            status=STATUS_NEEDS_AUTH if entry.auth_kind == AUTH_OAUTH2 else STATUS_CONNECTED,
            scopes=[],
            allowed_tools=clean_names(allowed_tools, label="工具白名单"),
            allowed_agent_ids=clean_names(allowed_agent_ids, label="Agent 白名单"),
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
        allowed_tools: list[str] | None = None,
        allowed_agent_ids: list[str] | None = None,
    ) -> ConnectorInstance:
        require_writable(instance, principal)
        if name is not None:
            cleaned = name.strip()
            if not cleaned:
                raise AppError(ErrorCode.VALIDATION_ERROR, "名称不能为空", status_code=422)
            if len(cleaned) > MAX_NAME:
                raise AppError(ErrorCode.VALIDATION_ERROR, f"名称最长 {MAX_NAME} 个字符", status_code=422)
            instance.name = cleaned
        if allowed_tools is not None:
            instance.allowed_tools = clean_names(allowed_tools, label="工具白名单")
        if allowed_agent_ids is not None:
            instance.allowed_agent_ids = clean_names(allowed_agent_ids, label="Agent 白名单")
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

    async def spec_ready(self, instance: ConnectorInstance) -> McpServerSpec:
        """执行 / 探活用的配置：OAuth 连接器先确保令牌可用（必要时刷新）。"""
        entry = require_entry(instance.kind)
        token = await ensure_access_token(self._db, instance) if entry.auth_kind == AUTH_OAUTH2 else None
        return build_spec(instance, entry, access_token=token)


def _actor_ids(principal: Principal | None) -> set[str]:
    if principal is None:
        return set()
    return {value for value in (principal.user_id, principal.key_id) if value}


async def resolve_connector_server(db: Session, name: str, *, agent_id: str | None = None) -> ConnectorSpec | None:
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

    if not agent_allowed(instance, agent_id):
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"连接器 {instance.name} 未授权给当前 Agent",
            status_code=403,
        )

    # OAuth 连接器可能已过期：这里顺手刷新，避免每次调用都 401。
    token = await ensure_access_token(db, instance) if entry.auth_kind == AUTH_OAUTH2 else None
    spec = build_spec(instance, entry, access_token=token)
    return ConnectorSpec(
        spec=spec,
        instance_id=instance.id,
        scope=instance.scope,
        owner_user_id=instance.owner_user_id,
    )
