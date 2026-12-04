"""存储 key 的安全归一化。

**为什么单独一个模块。** `safe_relative_path` 是多处 zip 解压与产物收集的地基：
执行器上报的路径、zip 成员名、技能包里的相对路径都过它。它原先住在
`app/services/artifacts.py`，但产物落盘已经收口到 `StorageBackend` 协议后面，
key 的校验规则必须和协议待在一起——否则每个后端实现都要自己抄一份路径校验，
抄漏一处就是一次目录穿越。

**规则逐字保留。** 这里的 `safe_relative_path` 与搬家之前**完全一致**（函数体
逐字搬运），包括那条「`.` 归一化之后 parts 是空的」的修复。调用方
`from app.services.artifacts.service import safe_relative_path` 仍然可用（那边做了再导出）。

`normalize_key` 在它之上只多一条前置规则：key 必须是**相对**路径。
"""

from __future__ import annotations

from pathlib import PurePosixPath

MAX_RELATIVE_PATH = 400


def safe_relative_path(raw: str) -> str | None:
    """把执行器上报的路径归一化成安全的相对 POSIX 路径，非法则返回 None。"""
    normalized = raw.replace("\\", "/").strip()
    if not normalized or len(normalized) > MAX_RELATIVE_PATH:
        return None
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    if not normalized:
        return None
    pure = PurePosixPath(normalized)
    if pure.is_absolute():
        return None
    # "." 归一化之后 parts 是空的——下面取 parts[0] 会 IndexError。
    # "." 不是理论情况：zip 成员名、URL 路径段都能是它。
    if not pure.parts:
        return None
    if any(part in ("..", "") for part in pure.parts):
        return None
    # Windows 盘符 / UNC 在 POSIX 语义下不是绝对路径，这里显式拒绝。
    if ":" in pure.parts[0]:
        return None
    return pure.as_posix()


def normalize_key(raw: str) -> str | None:
    """把存储 key 归一化成安全的相对 POSIX 路径，非法则返回 None。

    与 `safe_relative_path` 的唯一区别：**绝对路径直接拒绝**。

    `safe_relative_path` 是给「不可信上报路径」用的归一化器，它会把 `/a/b`
    变成 `a/b`（剥掉前导斜杠）。但存储 key 不是上报路径，它是命名空间里的
    地址：同一个 key 在任何后端上必须指向同一个东西。前导斜杠的写法在本地
    后端上无所谓，在别的后端上就可能变成「桶根目录」——所以这里先把它挡掉，
    再交给 `safe_relative_path` 做剩下的校验（不重写一套路径规则）。
    """
    if not isinstance(raw, str):
        return None
    candidate = raw.replace("\\", "/").strip()
    if not candidate or candidate.startswith("/"):
        return None
    return safe_relative_path(candidate)
