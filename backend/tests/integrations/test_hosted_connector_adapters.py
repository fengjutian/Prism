from __future__ import annotations

import asyncio
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from app.services.connectors.hosted import (
    clear_hosted_adapters,
    get_hosted_adapter,
    hosted_adapter_kinds,
    register_hosted_adapter,
)
from app.services.integrations.mcp_client import McpCallResult, McpTool, build_client
from app.services.integrations.mcp_pool import McpPool


class ExampleAdapter:
    def __init__(self) -> None:
        self.seen_credentials: dict[str, str] = {}

    async def list_tools(self, credentials: Mapping[str, str]) -> list[McpTool]:
        self.seen_credentials = dict(credentials)
        return [McpTool(name="example", description="Example", input_schema={"type": "object"})]

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any],
        credentials: Mapping[str, str],
    ) -> McpCallResult:
        self.seen_credentials = dict(credentials)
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


def test_build_client_routes_hosted_command_to_registered_adapter():
    adapter = ExampleAdapter()
    register_hosted_adapter("example-enterprise", adapter)
    config = SimpleNamespace(
        command="hosted:example-enterprise",
        args=[],
        env={"token": "secret"},
        url="",
        headers={},
    )

    async def run():
        client = build_client(config, timeout=5)
        await client.start()
        try:
            return await client.list_tools(), await client.call_tool("example", {"value": 1})
        finally:
            await client.close()

    tools, result = asyncio.run(run())

    assert [tool.name for tool in tools] == ["example"]
    assert result.text() == "example"
    assert adapter.seen_credentials == {"token": "secret"}


def test_mcp_pool_reuses_hosted_adapter_client():
    adapter = ExampleAdapter()
    register_hosted_adapter("example-enterprise", adapter)
    config = SimpleNamespace(
        command="hosted:example-enterprise",
        args=[],
        env={"token": "secret"},
        url="",
        headers={},
        timeout_seconds=10.0,
    )

    async def run():
        pool = McpPool(idle_seconds=60)
        try:
            async with pool.session("hosted-test", config, timeout=5) as first:
                assert (await first.list_tools())[0].name == "example"
            async with pool.session("hosted-test", config, timeout=5) as second:
                assert second is first
            assert pool.spawn_count == 1
        finally:
            await pool.close_all()

    asyncio.run(run())
