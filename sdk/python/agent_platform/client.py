"""Agent Platform 的最小 Python SDK。

只依赖标准库：自托管场景里，SDK 不应该为了发几个请求就拖进 httpx / requests。
传输层抽成 `transport` 可注入，测试不碰网络。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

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


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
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
            raise ApiError(
                status,
                "响应不是合法 JSON",
                details={"raw": raw[:200].decode(errors="replace")},
            ) from err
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
        return self.request("POST", f"/conversations/{conversation_id}/messages", {"content": content})

    def list_runs(self, *, agent_id: str | None = None, limit: int = 20) -> dict[str, Any]:
        query = f"?limit={limit}"
        if agent_id:
            query += f"&agent_id={agent_id}"
        return self.request("GET", f"/runs{query}")

    def usage_overview(self, *, days: int = 30) -> dict[str, Any]:
        return self.request("GET", f"/usage/overview?days={days}")

    # -- 连接器 ---------------------------------------------------------
    def enabled_models(self) -> list[str]:
        return self.request("GET", "/models/enabled")["models"]

    def discover_models(self) -> list[str]:
        return self.request("GET", "/models/discovery")["models"]

    def list_model_providers(self) -> list[dict[str, Any]]:
        return self.request("GET", "/models/providers")

    def list_model_presets(self) -> list[dict[str, Any]]:
        return self.request("GET", "/models/presets")

    def default_model(self) -> dict[str, Any]:
        return self.request("GET", "/models/default")

    def set_default_model(self, model: str) -> dict[str, Any]:
        return self.request("PUT", "/models/default", {"model": model})

    def save_model_provider(
        self,
        provider_id: str,
        *,
        name: str,
        base_url: str,
        api_key: str | None = None,
        enabled: bool = False,
        models: list[str] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": name,
            "base_url": base_url,
            "enabled": enabled,
            "models": models or [],
        }
        if api_key is not None:
            body["api_key"] = api_key
        return self.request("PUT", f"/models/providers/{provider_id}", body)

    def test_model_provider(self, provider_id: str) -> list[str]:
        return self.request("POST", f"/models/providers/{provider_id}/test")["models"]

    def list_skills(self, *, offset: int = 0, limit: int = 50) -> dict[str, Any]:
        return self.request("GET", f"/skills?offset={offset}&limit={limit}")

    def get_skill(self, skill_id: str) -> dict[str, Any]:
        return self.request("GET", f"/skills/{skill_id}")

    def create_skill(
        self,
        name: str,
        instructions: str,
        *,
        description: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            "/skills",
            {
                "name": name,
                "description": description,
                "instructions": instructions,
                "enabled": enabled,
            },
        )

    def import_skill(self, markdown: str) -> dict[str, Any]:
        return self.request("POST", "/skills/import", {"markdown": markdown})

    def update_skill(self, skill_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return self.request("PATCH", f"/skills/{skill_id}", patch)

    def delete_skill(self, skill_id: str) -> None:
        self.request("DELETE", f"/skills/{skill_id}")

    def list_connectors(self) -> list[dict[str, Any]]:
        """连接器目录（随服务端版本发布）。"""
        return self.request("GET", "/connectors/catalog")["connectors"]

    def list_connector_instances(self) -> list[dict[str, Any]]:
        """当前可见的已建立连接。"""
        return self.request("GET", "/connector-instances")["instances"]

    def create_connector_instance(
        self,
        kind: str,
        *,
        name: str = "",
        scope: str = "personal",
        credentials: dict[str, str] | None = None,
        allowed_tools: list[str] | None = None,
        allowed_agent_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "kind": kind,
            "name": name,
            "scope": scope,
            "credentials": credentials or {},
        }
        if allowed_tools:
            body["allowed_tools"] = allowed_tools
        if allowed_agent_ids:
            body["allowed_agent_ids"] = allowed_agent_ids
        return self.request("POST", "/connector-instances", body)

    def delete_connector_instance(self, instance_id: str) -> None:
        self.request("DELETE", f"/connector-instances/{instance_id}")

    def test_connector_instance(self, instance_id: str) -> dict[str, Any]:
        return self.request("POST", f"/connector-instances/{instance_id}/test")

    def sync_connector_tools(self, instance_id: str) -> dict[str, Any]:
        return self.request("POST", f"/connector-instances/{instance_id}/sync-tools")

    def connector_oauth_url(self, kind: str, instance_id: str) -> dict[str, Any]:
        """OAuth 授权地址；拿到后由人用浏览器打开（或 `open`）。"""
        return self.request(
            "GET",
            f"/connectors/{kind}/oauth/start?as_json=true&instance_id={instance_id}",
        )

    def list_secrets(self) -> list[dict[str, Any]]:
        return self.request("GET", "/secrets")

    def put_secret(self, name: str, value: str) -> dict[str, Any]:
        return self.request("POST", "/secrets", {"name": name, "value": value})

    def delete_secret(self, secret_id: str) -> None:
        self.request("DELETE", f"/secrets/{secret_id}")

    # ------------------------------------------------------------------
    # 工作流（V1.0 节点图）
    # ------------------------------------------------------------------

    def list_workflows(self, *, limit: int = 50) -> dict[str, Any]:
        return self.request("GET", f"/workflow-definitions?limit={limit}")

    def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        return self.request("GET", f"/workflow-definitions/{workflow_id}")

    def create_workflow(
        self,
        name: str,
        spec: dict[str, Any] | str,
        *,
        description: str | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        """创建定义。`spec` 可以是对象，也可以是 JSON 字符串。

        不在这里解析 YAML：SDK 只依赖标准库，不想为一种输入格式拖进 PyYAML。
        要 YAML 就先自己 `yaml.safe_load` 再传对象。
        """
        body: dict[str, Any] = {"name": name, "spec": _as_spec(spec), "enabled": enabled}
        if description is not None:
            body["description"] = description
        return self.request("POST", "/workflow-definitions", body)

    def update_workflow(self, workflow_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        if "spec" in patch:
            patch = {**patch, "spec": _as_spec(patch["spec"])}
        return self.request("PATCH", f"/workflow-definitions/{workflow_id}", patch)

    def delete_workflow(self, workflow_id: str) -> None:
        self.request("DELETE", f"/workflow-definitions/{workflow_id}")

    def validate_workflow(self, spec: dict[str, Any] | str) -> dict[str, Any]:
        return self.request("POST", "/workflow-specs/validate", {"spec": _as_spec(spec)})

    def workflow_diagram(self, workflow_id: str) -> dict[str, Any]:
        return self.request("GET", f"/workflow-definitions/{workflow_id}/diagram")

    def run_workflow(
        self,
        workflow_id: str,
        input: dict[str, Any] | None = None,  # noqa: A002 - 与 API 同名
    ) -> dict[str, Any]:
        return self.request("POST", f"/workflow-definitions/{workflow_id}/runs", {"input": input or {}})

    def list_workflow_executions(
        self, *, workflow_id: str | None = None, status: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        query = f"?limit={limit}"
        if workflow_id:
            query += f"&workflow_id={workflow_id}"
        if status:
            query += f"&status={status}"
        return self.request("GET", f"/workflow-executions{query}")

    def get_workflow_execution(self, execution_id: str) -> dict[str, Any]:
        return self.request("GET", f"/workflow-executions/{execution_id}")

    def resume_workflow_execution(self, execution_id: str) -> dict[str, Any]:
        return self.request("POST", f"/workflow-executions/{execution_id}/resume")

    def approve_workflow_execution(
        self,
        execution_id: str,
        *,
        approved: bool,
        reason: str | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"approved": approved}
        if reason is not None:
            body["reason"] = reason
        if token is not None:
            body["token"] = token
        return self.request("POST", f"/workflow-executions/{execution_id}/approve", body)

    # ------------------------------------------------------------------
    # 实例互联（Bridge）
    # ------------------------------------------------------------------

    def list_bridge_connections(self) -> list[dict[str, Any]]:
        return self.request("GET", "/bridge/connections")

    def create_bridge_connection(self, *, base_url: str, api_key: str, name: str = "") -> dict[str, Any]:
        """建一条出站连接。`api_key` 是对端管理员签发的一把 key。"""
        return self.request(
            "POST", "/bridge/connections", {"name": name, "base_url": base_url, "api_key": api_key}
        )

    def delete_bridge_connection(self, connection: str) -> None:
        self.request("DELETE", f"/bridge/connections/{connection}")

    def test_bridge_connection(self, connection: str) -> dict[str, Any]:
        return self.request("POST", f"/bridge/connections/{connection}/test")

    def bridge_agents(self) -> list[dict[str, Any]]:
        return self.request("GET", "/bridge/agents")

    def bridge_approvals(self, *, status: str = "pending") -> list[dict[str, Any]]:
        return self.request("GET", f"/bridge/approvals?status={status}")

    def bridge_decide(
        self,
        connection: str,
        approval_id: str,
        action: str,
        *,
        reason: str | None = None,
        answers: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """代为批准/拒绝/回答一条**对端**的审批。`action` ∈ approve/reject/answer。"""
        if action not in {"approve", "reject", "answer"}:
            raise ValueError("action 必须是 approve / reject / answer")
        body: dict[str, Any] = {}
        if reason:
            body["reason"] = reason
        if answers:
            body["answers"] = answers
        return self.request("POST", f"/bridge/connections/{connection}/approvals/{approval_id}/{action}", body)


def _as_spec(spec: dict[str, Any] | str) -> dict[str, Any] | str:
    """对象原样发；字符串原样发（JSON 或 YAML 都由服务端解析）。

    不在 SDK 里解析：解析只有服务端一份实现，客户端不必为一个输入格式装 YAML 库，
    也不会出现「SDK 认为合法、服务端认为不合法」的两套校验。
    """
    if isinstance(spec, dict | str):
        return spec
    raise ValueError("spec 必须是对象，或 JSON / YAML 文本")


__all__ = ["ApiError", "Client", "DEFAULT_URL", "Transport"]
