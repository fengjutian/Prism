"""Agent Platform 的最小 Python SDK。

只依赖标准库：自托管场景里，SDK 不应该为了发几个请求就拖进 httpx / requests。
传输层抽成 `transport` 可注入，测试不碰网络。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

DEFAULT_URL = "http://localhost:8000/api/v1"


@dataclass
class ApiError(Exception):
    """服务端返回的统一错误信封。"""

    status: int
    message: str
    code: str = ""
    request_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:  # pragma: no cover - 直接看 message 就够
        suffix = f"（{self.request_id}）" if self.request_id else ""
        return f"HTTP {self.status} {self.code or ''} {self.message}{suffix}".strip()


def _urllib_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - 固定 base_url
            return response.status, response.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()
    except urllib.error.URLError as err:
        raise ApiError(0, f"无法连接 {url}：{err.reason}") from err


class Client:
    """同步客户端。方法名与 REST 资源一一对应。"""

    def __init__(
        self,
        base_url: str = DEFAULT_URL,
        api_key: str = "",
        *,
        transport: Transport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._transport = transport or _urllib_transport

    # ------------------------------------------------------------------
    # 传输
    # ------------------------------------------------------------------

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = json.dumps(body).encode() if body is not None else None
        status, raw = self._transport(method, url, headers, payload)
        if status == 204 or not raw:
            if status >= 400:
                raise ApiError(status, f"HTTP {status}")
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as err:
            raise ApiError(status, "响应不是合法 JSON", details={"raw": raw[:200].decode(errors="replace")}) from err
        if status >= 400:
            error = data.get("error") or {}
            raise ApiError(
                status=status,
                message=str(error.get("message") or f"HTTP {status}"),
                code=str(error.get("code") or ""),
                request_id=error.get("request_id"),
                details=error.get("details") or {},
            )
        return data

    # ------------------------------------------------------------------
    # 资源
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        # /health 不在 /api/v1 下
        base = self.base_url[: -len("/api/v1")] if self.base_url.endswith("/api/v1") else self.base_url
        status, raw = self._transport("GET", f"{base}/health", {}, None)
        if status >= 400:
            raise ApiError(status, "健康检查失败")
        return json.loads(raw or b"{}")

    def list_agents(self, *, offset: int = 0, limit: int = 50) -> dict[str, Any]:
        return self.request("GET", f"/agents?offset={offset}&limit={limit}")

    def get_agent(self, agent_id: str) -> dict[str, Any]:
        return self.request("GET", f"/agents/{agent_id}")

    def create_agent(
        self,
        name: str,
        *,
        model: str | None = None,
        system_prompt: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"name": name}
        if model:
            body["model"] = model
        if system_prompt:
            body["system_prompt"] = system_prompt
        if description is not None:
            body["description"] = description
        return self.request("POST", "/agents", body)

    def create_conversation(
        self, agent_id: str, *, title: str = "New conversation", mode: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"title": title}
        if mode:
            body["mode"] = mode
        return self.request("POST", f"/agents/{agent_id}/conversations", body)

    def send_message(self, conversation_id: str, content: str) -> dict[str, Any]:
        return self.request(
            "POST", f"/conversations/{conversation_id}/messages", {"content": content}
        )

    def list_runs(self, *, agent_id: str | None = None, limit: int = 20) -> dict[str, Any]:
        query = f"?limit={limit}"
        if agent_id:
            query += f"&agent_id={agent_id}"
        return self.request("GET", f"/runs{query}")

    def usage_overview(self, *, days: int = 30) -> dict[str, Any]:
        return self.request("GET", f"/usage/overview?days={days}")

    def list_secrets(self) -> list[dict[str, Any]]:
        return self.request("GET", "/secrets")

    def put_secret(self, name: str, value: str) -> dict[str, Any]:
        return self.request("POST", "/secrets", {"name": name, "value": value})

    def delete_secret(self, secret_id: str) -> None:
        self.request("DELETE", f"/secrets/{secret_id}")


__all__ = ["ApiError", "Client", "DEFAULT_URL", "Transport"]
