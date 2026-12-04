"""渠道配置的加密、脱敏与合并。

和 Secret 一样，**数据库里不放明文凭据**：

- 加密用 `SECRETS_KEY`（base64 的 32 字节），AES-256-GCM；
- AAD 绑定 `channel:租户:渠道:字段`，把密文搬到别的渠道/租户会解密失败；
- 读接口只返回非敏感字段，并给出「哪些 secret 已设置」的名称列表；
- 更新时敏感字段传空字符串表示「保持原值」，避免前端回填密文。

没配 `SECRETS_KEY` 时创建渠道直接 503，不降级成明文——与 Secret 的立场一致。
"""

from __future__ import annotations

import json
from typing import Any

from app.core.errors import AppError, ErrorCode
from app.services.governance.secrets import (
    configured as secrets_configured,
)
from app.services.governance.secrets import (
    decrypt_for_aad,
    encrypt_for_aad,
)

ENC_PREFIX = "enc:v1:"
SECRETS_KEY_ENV = "SECRETS_KEY"


def _aad(tenant_id: str, channel_id: str, field: str) -> bytes:
    return f"channel:{tenant_id}:{channel_id}:{field}".encode()


def require_key() -> None:
    if not secrets_configured():
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"未配置 {SECRETS_KEY_ENV}：渠道凭据要求先设置一个 base64 的 32 字节密钥",
            status_code=503,
        )


def parse_config(config_json: str | None) -> dict[str, Any]:
    try:
        value = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def protect(
    tenant_id: str,
    channel_id: str,
    config: dict[str, Any],
    *,
    secret_fields: tuple[str, ...],
) -> str:
    """把敏感字段换成密文后序列化。调用方必须先完成配置校验。"""
    require_key()
    stored: dict[str, Any] = {}
    for key, value in config.items():
        if key in secret_fields and isinstance(value, str) and value:
            stored[key] = ENC_PREFIX + encrypt_for_aad(value, _aad(tenant_id, channel_id, key))
        else:
            stored[key] = value
    return json.dumps(stored, ensure_ascii=False, sort_keys=True)


def decrypt(
    tenant_id: str,
    channel_id: str,
    config_json: str | None,
    *,
    secret_fields: tuple[str, ...],
) -> dict[str, Any]:
    """返回明文配置，仅供适配器在内存里使用。"""
    config = parse_config(config_json)
    for key in secret_fields:
        value = config.get(key)
        if isinstance(value, str) and value.startswith(ENC_PREFIX):
            config[key] = decrypt_for_aad(
                value[len(ENC_PREFIX) :],
                _aad(tenant_id, channel_id, key),
                label=f"渠道凭据 {key}",
            )
    return config


def redact(config_json: str | None, *, secret_fields: tuple[str, ...]) -> tuple[dict[str, Any], list[str]]:
    """读接口用：去掉密文字段，返回已设置的 secret 名称。"""
    config = parse_config(config_json)
    secrets_set: list[str] = []
    for key in secret_fields:
        value = config.pop(key, None)
        if isinstance(value, str) and value:
            secrets_set.append(key)
    return config, secrets_set


def merge_secrets(
    existing: dict[str, Any],
    incoming: dict[str, Any],
    *,
    secret_fields: tuple[str, ...],
) -> dict[str, Any]:
    """合并更新：敏感字段传空字符串 / 不传，都保留旧值。"""
    merged = dict(incoming)
    for key in secret_fields:
        value = merged.get(key)
        if key not in merged:
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            merged.pop(key, None)
            if key in existing:
                merged[key] = existing[key]
    return merged
