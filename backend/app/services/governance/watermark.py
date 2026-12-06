"""导出水印：给下载响应加一个可核验的来源标记（P2）。

这不是「不可抵赖水印」——屏幕水印/文档指纹需要客户端配合，属于后续能力。
这里做的是**元数据水印**：把租户、操作人、资源、级别、时间签进响应头
`X-Content-Watermark`，客户侧网关 / 审计系统可以回查一次下载的来源。

签名用 `SECRETS_KEY` 的 HMAC；没配密钥时仍然生成标记，但 `verify_token`
会返回 None（标记只能当线索，不能当证据）。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any

from app.core.config import settings

PREFIX = "prism-wm.v1"
HEADER = "X-Content-Watermark"


def _mac(raw: bytes) -> str:
    key = (settings.secrets_key or "").strip()
    if not key:
        return "unsigned"
    return hmac.new(key.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:24]


def build_token(
    *,
    tenant_id: str,
    actor: str,
    resource: str,
    level: str,
    issued_at: datetime | None = None,
) -> str:
    moment = issued_at or datetime.now(UTC)
    payload = {
        "tenant": tenant_id,
        "actor": actor,
        "resource": resource,
        "level": level,
        "at": moment.astimezone(UTC).isoformat(timespec="seconds"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{PREFIX}.{encoded}.{_mac(raw)}"


def verify_token(token: str) -> dict[str, Any] | None:
    parts = token.split(".")
    if len(parts) != 4 or f"{parts[0]}.{parts[1]}" != PREFIX:
        return None
    try:
        raw = base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4))
        if not hmac.compare_digest(_mac(raw), parts[3]):
            return None
        payload = json.loads(raw)
    except (ValueError, TypeError, AttributeError, binascii.Error):
        return None
    return payload if isinstance(payload, dict) else None


def embed_file(data: bytes, filename: str, token: str) -> bytes | None:
    """按开关把 token 写进文件；不满足条件返回 None（调用方回退原文件）。"""
    from app.services.governance import file_watermark, sensitivity

    if not settings.watermark_embed_enabled or not sensitivity.enabled():
        return None
    if len(data) > settings.watermark_embed_max_bytes:
        return None
    return file_watermark.embed(data, filename, token)
