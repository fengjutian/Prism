from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from app.services.connectors.hosted import (
    clear_hosted_adapters,
    get_hosted_adapter,
    hosted_adapter_kinds,
    register_hosted_adapter,
)
from app.services.integrations.mcp_client import McpCallResult, McpTool


class ExampleAdapter:
    async def list_tools(self, credentials: Mapping[str, str]) -> list[McpTool]:
        return [McpTool(name="example", description="Example", input_schema={"type": "object"})]

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any],
        credentials: Mapping[str, str],
    ) -> McpCallResult:
        return McpCallResult(content=[{"type": "text", "text": name}])


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_hosted_adapters()
    yield
    clear_hosted_adapters()


def test_hosted_adapter_registry_accepts_provider_without_remote_mcp():
    adapter = ExampleAdapter()
    register_hosted_adapter("example-enterprise", adapter)
    assert get_hosted_adapter("example-enterprise") is adapter
    assert hosted_adapter_kinds() == frozenset({"example-enterprise"})


@pytest.mark.parametrize("kind", ["github", "slack", "notion"])
def test_hosted_adapter_registry_rejects_provider_with_remote_mcp(kind: str):
    with pytest.raises(ValueError, match="official remote MCP"):
        register_hosted_adapter(kind, ExampleAdapter())


def test_hosted_adapter_registry_rejects_duplicate_kind():
    register_hosted_adapter("example-enterprise", ExampleAdapter())
    with pytest.raises(ValueError, match="already registered"):
        register_hosted_adapter("example-enterprise", ExampleAdapter())
