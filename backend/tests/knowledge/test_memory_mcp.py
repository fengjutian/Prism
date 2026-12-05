"""M5：记忆的 MCP 传输（多终端共享同一份记忆）。"""

import pytest


def _rpc(client, method: str, params=None, request_id: int = 1, headers=None):
    return client.post(
        "/api/v1/mcp/memory",
        json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
        headers=headers or {},
    )


def test_initialize_negotiates_protocol(client):
    response = _rpc(client, "initialize", {"protocolVersion": "2025-06-18"})
    assert response.status_code == 200
    body = response.json()
    assert body["result"]["protocolVersion"] == "2025-06-18"
    assert body["result"]["serverInfo"]["name"] == "open-agent-os-memory"


def test_tools_list_exposes_memory_tools(client):
    response = _rpc(client, "tools/list")
    names = {tool["name"] for tool in response.json()["result"]["tools"]}
    assert names == {"memory_search", "memory_get", "memory_save"}


def test_save_then_search_roundtrip(client):
    saved = _rpc(
        client,
        "tools/call",
        {"name": "memory_save", "arguments": {"content": "MCP 终端共享的记忆"}},
    ).json()
    assert not saved["result"].get("isError"), saved
    assert "已记住" in saved["result"]["content"][0]["text"]

    found = _rpc(
        client,
        "tools/call",
        {"name": "memory_search", "arguments": {"query": "共享的记忆"}},
    ).json()
    assert "MCP 终端共享的记忆" in found["result"]["content"][0]["text"]


def test_read_only_key_cannot_save(client, make_key):
    viewer = make_key("viewer")
    response = _rpc(
        client,
        "tools/call",
        {"name": "memory_save", "arguments": {"content": "只读凭据不该写"}},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    body = response.json()
    assert body["result"]["isError"] is True


def test_origin_header_is_rejected(client):
    response = client.post(
        "/api/v1/mcp/memory",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_unknown_method_is_rejected(client):
    body = _rpc(client, "no/such/method").json()
    assert body["error"]["code"] == -32601


def test_notification_gets_202(client):
    response = client.post(
        "/api/v1/mcp/memory", json={"jsonrpc": "2.0", "method": "tools/list"}
    )
    assert response.status_code == 202
