"""执行器镜像策略：格式校验、摘要固定、白名单。

为什么需要这一层：`executor_image` 和工具 `config.image` 都是"跑什么镜像"的开关。
用 tag（`python:3.12-slim`）意味着**同一个名字可以指向不同内容**——上游重推一次 tag，
下次执行跑的就是另一个镜像了。生产环境应当固定到 `@sha256:` 摘要。

三个开关，默认都不改变现有行为：

- `EXECUTOR_REQUIRE_IMAGE_DIGEST=true`：镜像必须带 `@sha256:<64 hex>`；
- `EXECUTOR_IMAGE_ALLOWLIST=a@sha256:...,b:tag`：非空时只允许清单内的镜像；
- 格式校验（字符集、不能以 `-` 开头、摘要格式）始终生效。

同一个模块里还有**网络策略**（`validate_network`）：网络是沙箱逃逸与数据外泄的
主要通道，所以它跟镜像走同一套信任级别——平台级白名单说了算，工具只能在
白名单里挑。
"""

from __future__ import annotations

import re

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

MAX_IMAGE_LENGTH = 200
MAX_NETWORK_LENGTH = 64

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_ALLOWED_CHARS = re.compile(r"^[A-Za-z0-9._\-/:@]+$")
# 网络名：字母数字开头，只允许 . _ -（不能以 - 开头，否则 docker 当成选项）
_NETWORK_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,63}$")

# 永远不可用的网络。host 把容器接进宿主机网络栈，能访问宿主机所有端口，
# 等于绕过全部隔离——它不是「白名单里的一个名字」，是根本不该出现的开关。
FORBIDDEN_NETWORKS = frozenset({"host"})

# 禁网。不在白名单里也允许——关掉网络永远不是提权。
DEFAULT_NETWORK = "none"


def _split_digest(image: str) -> tuple[str, str | None]:
    if "@" not in image:
        return image, None
    name, _, digest = image.partition("@")
    return name, digest


def validate_image(
    image: str,
    *,
    require_digest: bool | None = None,
    allowlist: str | None = None,
) -> str:
    """校验并返回规范化后的镜像名；不合法直接抛 AppError。"""
    require_digest = (
        settings.executor_require_image_digest if require_digest is None else require_digest
    )
    raw_allowlist = settings.executor_image_allowlist if allowlist is None else allowlist

    value = (image or "").strip()
    if not value:
        raise AppError(ErrorCode.VALIDATION_ERROR, "镜像名不能为空", status_code=422)
    if len(value) > MAX_IMAGE_LENGTH:
        raise AppError(ErrorCode.VALIDATION_ERROR, "镜像名过长", status_code=422)

    # 与 Rust 侧 check_image 同一套规则：不能以 '-' 开头（会被 docker 当成选项），
    # 字符集只允许镜像名合法字符。
    if not value[0].isalnum():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "镜像必须以字母或数字开头（防止被当作 docker 选项）",
            status_code=422,
        )
    if not _ALLOWED_CHARS.match(value):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "镜像含有不支持的字符（仅允许字母、数字和 . _ - / : @）",
            status_code=422,
        )

    name, digest = _split_digest(value)
    if digest is not None:
        if not _DIGEST.match(digest):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "镜像摘要格式错误，应为 @sha256:<64 位小写十六进制>",
                status_code=422,
            )
        if not name:
            raise AppError(ErrorCode.VALIDATION_ERROR, "镜像名不能为空", status_code=422)
    elif require_digest:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "当前配置要求镜像固定到 @sha256: 摘要（EXECUTOR_REQUIRE_IMAGE_DIGEST=true）",
            status_code=422,
        )

    allowed = [item.strip() for item in (raw_allowlist or "").split(",") if item.strip()]
    if allowed and value not in allowed:
        raise AppError(
            ErrorCode.POLICY_DENIED,
            f"镜像不在白名单内：{value}",
            status_code=403,
        )

    return value


def is_digest_pinned(image: str) -> bool:
    _, digest = _split_digest(image or "")
    return digest is not None and bool(_DIGEST.match(digest))


def network_allowlist(allowlist: str | None = None) -> list[str]:
    """平台级允许的网络名清单。"""
    raw = settings.executor_network_allowlist if allowlist is None else allowlist
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


def validate_network(
    network: str | None,
    *,
    allowlist: str | None = None,
) -> str:
    """校验并返回规范化后的网络名；不合法直接抛 AppError。

    规则：

    - 缺省或空 → `none`（完全禁网）；
    - `host` **永远拒绝**——它把容器接进宿主机网络栈，能访问宿主机所有端口，
      等于绕过全部隔离。白名单也不能开它；
    - 其它网络名必须在平台白名单（`EXECUTOR_NETWORK_ALLOWLIST`）里。
      白名单为空时，除了 `none` 谁都不许用——这与既有行为一致。

    校验在**注册时**与**执行时**各做一次：白名单可能被运维收紧，
    已经注册的老工具必须立刻失效，不能继续用网。
    """
    value = (network or "").strip() or DEFAULT_NETWORK
    if len(value) > MAX_NETWORK_LENGTH:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"网络名过长（最多 {MAX_NETWORK_LENGTH} 字符）",
            status_code=422,
        )
    if value in FORBIDDEN_NETWORKS:
        raise AppError(
            ErrorCode.POLICY_DENIED,
            f"网络 {value} 永远不可用：它把容器接进宿主机网络栈，等于绕过隔离",
            status_code=403,
        )
    if not _NETWORK_PATTERN.match(value):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "网络名不合法（只允许字母、数字和 . _ -，且不能以 - 开头）",
            status_code=422,
        )
    if value != DEFAULT_NETWORK:
        allowed = network_allowlist(allowlist)
        if value not in allowed:
            raise AppError(
                ErrorCode.POLICY_DENIED,
                f"网络不在白名单内：{value}"
                "（白名单由 EXECUTOR_NETWORK_ALLOWLIST 配置，空表示完全禁网）",
                status_code=403,
            )
    return value
