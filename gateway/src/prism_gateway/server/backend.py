"""带服务签名的后端客户端。

网关进程不直接访问数据库，所有需要租户/会话/Agent 的操作都通过宿主内部
接口完成。请求体用服务凭据做 HMAC，避免只靠内网边界。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx

_HEADER_TIMESTAMP = "X-Gateway-Timestamp"
_HEADER_SIGNATURE = "X-Gateway-Signature"


class BackendError(RuntimeError):
    """内部接口失败；`status_code` 用于映射回平台回调的响应。"""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class BackendClient:
    def __init__(
        self,
        base_url: str,
        service_key: str,
        *,
        timeout_seconds: float = 150.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._service_key = service_key
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        canonical = f"{method}\n{path}\n{timestamp}\n".encode("utf-8") + body
        signature = hmac.new(
            self._service_key.encode("utf-8"),
            canonical,
            hashlib.sha256,
        ).hexdigest()
        headers = {
            _HEADER_TIMESTAMP: timestamp,
            _HEADER_SIGNATURE: signature,
        }
        if body:
            headers["content-type"] = "application/json"
        try:
            response = await self._client.request(method, path, content=body, headers=headers)
        except httpx.HTTPError as exc:
            raise BackendError(502, f"后端不可达（{type(exc).__name__}）") from exc
        if response.status_code >= 400:
            # 错误体可能含内部细节，只保留截断后的文本，不打印请求体。
            detail = response.text[:300]
            raise BackendError(response.status_code, detail or f"后端返回 {response.status_code}")
        return response.json()

    async def channel(self, channel_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/api/v1/internal/channels/{channel_id}")

    async def post_message(self, channel_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/api/v1/internal/channels/{channel_id}/messages", payload)

    async def event(self, channel_id: str, event_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/api/v1/internal/channels/{channel_id}/events/{event_id}",
            payload,
        )
