"""电脑操作的授权模型（内部编号 233 的核心）。

为什么必须有这一层：这组能力能把**键盘输入和鼠标点击送到用户真实桌面上**。
一个模型如果能随便敲键盘，它就能替用户在网银里点「确认支付」。所以授权不是
「有没有开这个功能」，而是「**这一次、这一个窗口范围内**允许做什么」。

## 状态机

授权是一条**有界、可撤销、会自己过期**的凭证：

.. code-block:: text

    request_grant ──▶ active ──┬──▶ expired   （ttl 到期，自动失效）
        ▲                     └──▶ revoked   （显式撤销，立即失效）
        │
    revoke_grant

四条失效路径，任何一条命中都让授权**立刻不可用**：

1. **过期**：``expires_at`` 是硬边界，到点自动作废，不需要谁去清理；
2. **撤销**：``revoke_grant`` 显式作废；
3. **作用域不符**：``screen`` 的授权不能操作键盘，``input`` 的授权不能被当成截屏授权；
4. **窗口不在范围内**：授权只覆盖签发时声明的窗口标题。

## 两条独立的授权线

``screen``（截屏）与 ``input``（键鼠）是**两种作用域，分开授权**：

- 能看屏幕不等于能敲键盘——拿到截屏权不代表能操作；
- 反过来也一样，键鼠授权只覆盖「操作」，不覆盖「读取屏幕内容」。

## 平台白名单是**上限**，不是建议

``settings.computer_allowed_windows`` 非空时，它是运维划定的**硬边界**：
签发授权时必须与它有交集，执行时目标窗口也必须落在它里面。这样即使某次
授权签发得宽，也不可能越到平台允许的窗口之外。
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, replace

from app.core.config import settings
from app.core.tenancy import current_tenant
from app.services.computer import AuthorizationError

#: 授权的两种作用域：截屏与键鼠**分开**授权。
SCREEN_SCOPE = "screen"
INPUT_SCOPE = "input"
SCOPES: tuple[str, ...] = (SCREEN_SCOPE, INPUT_SCOPE)

#: 授权有效期的上限（秒）。签发时传入的 TTL 会被**封顶**到这个值——
#: 一次授权不该比一个工作日还长，否则它就退化成了永久授权。
MAX_TTL_SECONDS = 3600

#: 进程内同时存活的授权条数上限。表是**有界**的：超出时先清过期 / 已撤销的，
#: 仍然超出就拒绝签发（宁可少一个授权，也不要一张无限膨胀的表）。
MAX_ACTIVE_GRANTS = 64


@dataclass(frozen=True)
class ComputerGrant:
    """一条授权凭证。不可变：撤销与过期都通过**换一条新记录**表达。"""

    id: str
    scope: str
    windows: tuple[str, ...]
    expires_at: float
    revoked: bool


_LOCK = threading.Lock()
#: 租户 → {grant_id: grant}。授权是**按租户隔离**的：另一个租户拿不到本租户的
#: 授权，「当前租户里唯一有效的授权」才有意义。
_GRANTS: dict[str, dict[str, ComputerGrant]] = {}


def _allowed_windows() -> tuple[str, ...]:
    """平台允许操作的窗口标题白名单（大小写不敏感的子串匹配）。"""
    raw = settings.computer_allowed_windows.strip()
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _matches(title: str, patterns: tuple[str, ...]) -> bool:
    """窗口标题是否命中任一模式（大小写不敏感的子串匹配）。"""
    if not patterns:
        return False
    lowered = title.lower()
    return any(pattern.lower() in lowered for pattern in patterns)


def _patterns_intersect(requested: tuple[str, ...], allowed: tuple[str, ...]) -> bool:
    """两组窗口模式是否「有交集」。

    两组都是**子串模式**（平台白名单与授权声明都是「标题里含有这段文字」），
    所以两个模式相交的条件是：其中一个是另一个的子串。例如平台允许
    ``"chrome"``、申请 ``"Google Chrome"`` → 相交（平台的 ``chrome`` 是
    ``google chrome`` 的子串）；平台允许 ``"chrome"``、申请 ``"notepad"``
    → 不相交。
    """
    for left in requested:
        for right in allowed:
            if left.lower() in right.lower() or right.lower() in left.lower():
                return True
    return False


def _tenant_grants() -> dict[str, ComputerGrant]:
    return _GRANTS.setdefault(current_tenant(), {})


def _prune(table: dict[str, ComputerGrant]) -> None:
    """清掉已经**死透**的授权（过期或已撤销），让表保持有界。

    只在**签发新授权**时调用（表快满了才清）。平时不清，原因是：
    「这条授权过期了」和「这条授权被撤销了」是两条有用的信息——
    ``authorize`` 要能区分「找不到」「已撤销」「已过期」三种拒绝理由。
    """
    now = time.time()
    for grant_id in [gid for gid, grant in table.items() if grant.revoked or grant.expires_at <= now]:
        del table[grant_id]


def request_grant(
    scope: str,
    *,
    windows: list[str] | None = None,
    ttl_seconds: int | None = None,
) -> ComputerGrant:
    """签发一条授权。

    :param scope: ``"screen"`` 或 ``"input"``，其它值直接报错。
    :param windows: 允许操作的窗口标题（子串匹配）；留空表示不限窗口。
    :param ttl_seconds: 有效期秒数，缺省取 ``settings.computer_authorize_ttl_seconds``，
        并且**封顶**到 :data:`MAX_TTL_SECONDS`。
    :raises AuthorizationError: 作用域非法、TTL 非法，或申请的窗口与平台白名单无交集。
    """
    if scope not in SCOPES:
        raise AuthorizationError(f"unsupported scope: {scope}", reason="invalid_scope")
    ttl = settings.computer_authorize_ttl_seconds if ttl_seconds is None else ttl_seconds
    if ttl <= 0:
        raise AuthorizationError("ttl must be positive", reason="invalid_ttl")
    ttl = min(int(ttl), MAX_TTL_SECONDS)

    requested = tuple(item.strip() for item in (windows or []) if item.strip())
    allowed = _allowed_windows()
    if allowed and not _patterns_intersect(requested, allowed):
        # 平台白名单是硬边界：不允许签发一个覆盖了平台禁用窗口的授权。
        raise AuthorizationError(
            "requested windows are outside the platform allowlist",
            reason="window_not_allowed",
        )

    grant = ComputerGrant(
        id=uuid.uuid4().hex,
        scope=scope,
        windows=requested,
        expires_at=time.time() + ttl,
        revoked=False,
    )
    with _LOCK:
        table = _tenant_grants()
        _prune(table)
        if len(table) >= MAX_ACTIVE_GRANTS:
            raise AuthorizationError("too many active grants", reason="grant_table_full")
        table[grant.id] = grant
    return grant


def get_grant(grant_id: str) -> ComputerGrant | None:
    """按 ID 取授权（不管是否已失效，取到就能看出它过期了没）。"""
    with _LOCK:
        return _tenant_grants().get(grant_id)


def revoke_grant(grant_id: str) -> bool:
    """撤销授权。返回是否确实撤销了一条**存在且未撤销**的授权。"""
    with _LOCK:
        table = _tenant_grants()
        grant = table.get(grant_id)
        if grant is None or grant.revoked:
            return False
        table[grant_id] = replace(grant, revoked=True)
        return True


def active_grants(scope: str | None = None) -> list[ComputerGrant]:
    """当前租户里**仍然有效**的授权（过期与已撤销的不在这里）。"""
    now = time.time()
    with _LOCK:
        table = _tenant_grants()
        return [
            grant
            for grant in table.values()
            if not grant.revoked and grant.expires_at > now and (scope is None or grant.scope == scope)
        ]


def authorize(grant_id: str, scope: str, *, window_title: str = "") -> None:
    """校验一条授权是否足以执行某个动作；不满足就抛 :class:`AuthorizationError`。

    依次校验四件事，任何一条不满足都拒绝：

    1. 授权存在；
    2. 未被撤销；
    3. 未过期；
    4. 作用域匹配（``screen`` 的授权不能操作键盘）；
    5. 目标窗口标题落在授权范围内（授权未声明窗口时不限）。

    平台白名单（``settings.computer_allowed_windows``）在这里再查一次——
    签发时查过还不够：白名单可能在这条授权签发**之后**才被收紧。
    """
    grant = get_grant(grant_id)
    if grant is None:
        raise AuthorizationError("unknown grant", reason="grant_not_found")
    if grant.revoked:
        raise AuthorizationError("grant has been revoked", reason="grant_revoked")
    if grant.expires_at <= time.time():
        raise AuthorizationError("grant has expired", reason="grant_expired")
    if grant.scope != scope:
        raise AuthorizationError(f"grant scope {grant.scope} does not cover {scope}", reason="scope_mismatch")

    allowed = _allowed_windows()
    if allowed and not _matches(window_title, allowed):
        raise AuthorizationError("target window is outside the platform allowlist", reason="window_not_allowed")
    if grant.windows and not _matches(window_title, grant.windows):
        raise AuthorizationError("target window is outside the grant scope", reason="window_not_allowed")


__all__ = [
    "INPUT_SCOPE",
    "MAX_ACTIVE_GRANTS",
    "MAX_TTL_SECONDS",
    "SCOPES",
    "SCREEN_SCOPE",
    "ComputerGrant",
    "active_grants",
    "authorize",
    "get_grant",
    "request_grant",
    "revoke_grant",
]
