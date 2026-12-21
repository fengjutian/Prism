"""Minimal registry for platform-hosted connector adapters.

Hosted adapters are an escape hatch for providers without an official remote MCP
server. They deliberately expose the same tool/result value objects as the MCP
client layer, but registration alone does not alter connector instance, tenancy,
credential storage, or the existing MCP execution path.

The registry/protocol design is informed by Octop's connector gateway package.
Copyright (c) 2026 Octop, used under the MIT License. See ``Octop/LICENSE``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from app.services.connectors.catalog import get_entry
from app.services.integrations.mcp_client import McpCallResult, McpError, McpTool

HOSTED_COMMAND_PREFIX = "hosted:"


@runtime_checkable
class HostedConnectorAdapter(Protocol):
    """Provider implementation hosted by this application.

    Credentials are supplied per call by the existing connector instance service;
    adapters must never persist or log them.
    """

    async def list_tools(self, credentials: Mapping[str, str]) -> list[McpTool]: ...

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any],
        credentials: Mapping[str, str],
    ) -> McpCallResult: ...


_adapters: dict[str, HostedConnectorAdapter] = {}


def register_hosted_adapter(kind: str, adapter: HostedConnectorAdapter) -> None:
    """Register an adapter only when no official remote MCP is catalogued."""
    normalized = kind.strip().lower()
    if not normalized:
        raise ValueError("hosted connector kind is required")
    entry = get_entry(normalized)
    if entry is not None and not entry.hosted:
        raise ValueError(f"connector {normalized} already has an official remote MCP server")
    if not isinstance(adapter, HostedConnectorAdapter):
        raise TypeError("adapter must implement HostedConnectorAdapter")
    if normalized in _adapters:
        raise ValueError(f"hosted connector adapter {normalized} is already registered")
    _adapters[normalized] = adapter


def get_hosted_adapter(kind: str) -> HostedConnectorAdapter | None:
    return _adapters.get(kind.strip().lower())


def hosted_adapter_kinds() -> frozenset[str]:
    return frozenset(_adapters)


def clear_hosted_adapters() -> None:
    """Clear process-local registrations; intended for tests and app reloads."""
    _adapters.clear()


def hosted_kind_from_command(command: str) -> str | None:
    text = command.strip()
    if not text.startswith(HOSTED_COMMAND_PREFIX):
        return None
    kind = text[len(HOSTED_COMMAND_PREFIX) :].strip().lower()
    return kind or None


class HostedConnectorClient:
    """MCP-client-compatible façade over a registered in-process adapter."""

    def __init__(self, *, kind: str, credentials: Mapping[str, str]) -> None:
        self._kind = kind.strip().lower()
        self._credentials = {str(key): str(value) for key, value in credentials.items()}
        self._adapter: HostedConnectorAdapter | None = None
        self.server_info: dict[str, Any] = {}

    async def __aenter__(self) -> HostedConnectorClient:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def start(self) -> None:
        adapter = get_hosted_adapter(self._kind)
        if adapter is None:
            raise McpError(f"hosted connector adapter is not registered: {self._kind}")
        self._adapter = adapter
        self.server_info = {"name": self._kind, "transport": "hosted"}

    async def close(self) -> None:
        self._adapter = None

    def is_alive(self) -> bool:
        return self._adapter is not None

    def _ready(self) -> HostedConnectorAdapter:
        if self._adapter is None:
            raise McpError(f"hosted connector adapter is not started: {self._kind}")
        return self._adapter

    async def list_tools(self) -> list[McpTool]:
        try:
            return await self._ready().list_tools(self._credentials)
        except McpError:
            raise
        except Exception as exc:
            raise McpError(f"hosted connector failed to list tools: {self._kind}") from exc

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> McpCallResult:
        try:
            return await self._ready().call_tool(name, arguments, self._credentials)
        except McpError:
            raise
        except Exception as exc:
            raise McpError(f"hosted connector tool failed: {self._kind}/{name}") from exc
