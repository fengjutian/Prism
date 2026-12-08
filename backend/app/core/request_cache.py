"""请求级只读缓存。

一次 HTTP 请求里，身份与授权相关的少数几个事实会被反复读取：鉴权依赖读一次，
之后每个 `abac.enforce()` 又各读一次。它们在一个请求内不会变，重复查询是纯浪费。

缓存挂在 `Session.info` 上而不是模块级字典：Session 由 `db/session.py` 的
`get_db()` 按请求创建，所以作用域天然等于「一次请求」——不需要显式清理钩子，
也不会跨请求、跨租户泄漏。后台循环自己开 Session 时同样成立（作用域是一次任务）。

只缓存**普通值**（`str` / `frozenset` / dataclass），**绝不缓存 ORM 实例**：
`expire_on_commit=True` 下实例在 commit 之后就过期，再访问属性会反向触发一次
刷新查询，比不缓存更糟。

写操作如果会影响本请求后续的判定（例如改了成员关系或组共享），应显式调用
`clear()`；不调用的话，本请求后续读到的是改动前的值。
"""

from __future__ import annotations

from collections.abc import Callable, Hashable

from sqlalchemy.orm import Session

_KEY = "oaos_request_cache"


def cached[T](db: Session, key: Hashable, factory: Callable[[], T]) -> T:
    """取缓存；没有就调用 `factory` 算一次。`key` 必须唯一描述 factory 的结果。"""
    cache = db.info.get(_KEY)
    if cache is None:
        cache = {}
        db.info[_KEY] = cache
    if key not in cache:
        cache[key] = factory()
    return cache[key]


def clear(db: Session) -> None:
    """显式失效：让本请求后续的读取重新回源。"""
    db.info.pop(_KEY, None)
