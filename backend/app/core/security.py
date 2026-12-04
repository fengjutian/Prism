"""认证与最小 RBAC 的静态定义。

设计取舍：

- 用 **API Key** 而不是 OIDC：自托管场景下不需要外部 IdP 就能跑起来，
  后续接入 OIDC 时只需替换「凭据 → Principal」这一段，权限矩阵可以复用。
- 只保存密钥的 SHA-256 摘要。密钥本身是高熵随机串（非用户口令），
  因此不需要 bcrypt/argon2 这类慢哈希。
- 角色 → 权限是写死的矩阵，不允许通过 API 改；避免「改权限」本身成为攻击面。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass, field

KEY_PREFIX = "oak_"

# 权限点
READ = "read"
WRITE_AGENTS = "write:agents"
INVOKE_TOOLS = "invoke:tools"
WRITE_TOOLS = "write:tools"
WRITE_POLICY = "write:policy"
WRITE_KEYS = "write:keys"
WRITE_SKILLS = "write:skills"
WRITE_MEMBERS = "write:members"
# 写 secret（凭据）。只给 admin：读得到名称不等于用得起来，写进去的却是真凭据。
WRITE_SECRETS = "write:secrets"
# 写自己的偏好（语言、主题……）。**所有角色都有**：它只影响本人看到的界面，
# 不触碰任何共享数据，所以不构成提权路径。
WRITE_PREFERENCES = "write:preferences"

ALL_PERMISSIONS: frozenset[str] = frozenset(
    {
        READ,
        WRITE_AGENTS,
        INVOKE_TOOLS,
        WRITE_TOOLS,
        WRITE_POLICY,
        WRITE_KEYS,
        WRITE_SKILLS,
        WRITE_MEMBERS,
        WRITE_SECRETS,
        WRITE_PREFERENCES,
    }
)

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    # 只读：可以看 Agent、会话、消息、工具、审计，并写自己的偏好
    "viewer": frozenset({READ, WRITE_PREFERENCES}),
    # 开发者：可以建 Agent、发消息、调用已被放行的工具，但不能改工具与策略
    "developer": frozenset({READ, WRITE_AGENTS, INVOKE_TOOLS, WRITE_PREFERENCES}),
    # 管理员：全部
    "admin": ALL_PERMISSIONS,
}

ROLES: frozenset[str] = frozenset(ROLE_PERMISSIONS)


@dataclass(frozen=True)
class Principal:
    """一次请求的身份。"""

    key_id: str
    name: str
    role: str
    permissions: frozenset[str] = field(default_factory=frozenset)
    # 凭据来源：api_key / oidc / none（认证关闭时的匿名）
    auth_method: str = "api_key"
    # 所属租户；所有数据访问都会被限制在这个租户内
    tenant_id: str = "default"
    # 平台超管：可跨租户读用量与成本。**不随角色自动获得**，只能由引导/运维授予。
    platform_admin: bool = False
    # 这次请求代表**哪个人**（users.id）。
    #
    # 与 `key_id` 的分工：`key_id` 是**凭据**（限流、配额、审计主体都用它），
    # 语义完全不变；`user_id` 是**人**——偏好这类个人数据按人存，
    # 这样同一个人用两把密钥登录看到的是同一套偏好。
    # 空串表示「还没解析到人」（匿名开发模式或解析失败）。
    user_id: str = ""
    # 身份来源提供的邮箱（OIDC 的 email claim）。**只用于认领身份**：
    # 邀请流程按邮箱把「被邀人」和「平台已知的账号」对上号
    # （见 services/identity/membership_invitations.py）。没给就是空串。
    email: str = ""
    # 代操作：非空表示这次请求代表 impersonator（平台超管）；tenant_id 是目标租户。
    impersonator: str = ""
    impersonation_mode: str = ""

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def is_anonymous(self) -> bool:
        return self.key_id == "anonymous"


# 仅在 AUTH_ENABLED=false（本地开发）时使用：等价于匿名管理员。
ANONYMOUS_ADMIN = Principal(
    key_id="anonymous",
    name="anonymous",
    role="admin",
    permissions=ALL_PERMISSIONS,
    auth_method="none",
    tenant_id="default",
)


def principal_for(
    *,
    key_id: str,
    name: str,
    role: str,
    auth_method: str = "api_key",
    tenant_id: str = "default",
    platform_admin: bool = False,
    user_id: str = "",
    email: str = "",
    impersonator: str = "",
    impersonation_mode: str = "",
) -> Principal:
    return Principal(
        key_id=key_id,
        name=name,
        role=role,
        permissions=ROLE_PERMISSIONS.get(role, frozenset()),
        auth_method=auth_method,
        tenant_id=tenant_id,
        platform_admin=platform_admin,
        user_id=user_id,
        email=email,
        impersonator=impersonator,
        impersonation_mode=impersonation_mode,
    )


def hash_api_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def key_prefix(raw: str) -> str:
    """用于列表展示的前缀，不参与鉴权。"""
    return raw[:12]


# ---------------------------------------------------------------------------
# 用户名密码登录
# ---------------------------------------------------------------------------

SESSION_PREFIX = "sess_"
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


def hash_password(password: str) -> str:
    """scrypt 慢哈希；格式自带参数，未来调参不需要迁移数据。"""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P
    )
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N,
        _SCRYPT_R,
        _SCRYPT_P,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
        )
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except (ValueError, TypeError):
        return False


# 用户不存在时也跑一次 scrypt，避免响应时间暴露用户名是否存在。
DUMMY_PASSWORD_HASH = hash_password("not-a-real-password")


def generate_session_token() -> str:
    return SESSION_PREFIX + secrets.token_urlsafe(32)


def hash_session_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def looks_like_session_token(raw: str) -> bool:
    return raw.startswith(SESSION_PREFIX)
