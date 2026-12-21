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
from app.services.integrations.mcp_client import McpCallResult, McpTool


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
    if entry is not None and entry.mcp_url:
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
