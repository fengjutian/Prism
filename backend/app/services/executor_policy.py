"""执行器镜像策略：格式校验、摘要固定、白名单。

为什么需要这一层：`executor_image` 和工具 `config.image` 都是"跑什么镜像"的开关。
用 tag（`python:3.12-slim`）意味着**同一个名字可以指向不同内容**——上游重推一次 tag，
下次执行跑的就是另一个镜像了。生产环境应当固定到 `@sha256:` 摘要。

三个开关，默认都不改变现有行为：

- `EXECUTOR_REQUIRE_IMAGE_DIGEST=true`：镜像必须带 `@sha256:<64 hex>`；
- `EXECUTOR_IMAGE_ALLOWLIST=a@sha256:...,b:tag`：非空时只允许清单内的镜像；
- 格式校验（字符集、不能以 `-` 开头、摘要格式）始终生效。
"""

from __future__ import annotations

import re

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

MAX_IMAGE_LENGTH = 200

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_ALLOWED_CHARS = re.compile(r"^[A-Za-z0-9._\-/:@]+$")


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
