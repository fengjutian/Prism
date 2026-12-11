"""M5：记忆 MCP 的终端令牌（只读/读写、可吊销）。"""


def _create(client, *, label="cursor", read_only=True) -> dict:
    response = client.post("/api/v1/memories/tokens", json={"label": label, "read_only": read_only})
    assert response.status_code == 201, response.text
    return response.json()


def _rpc(client, token: str, method: str, params=None):
    return client.post(
        "/api/v1/mcp/memory",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_created_token_is_shown_once(client):
    created = _create(client)
    assert created["token"].startswith("mmt_")
    assert created["read_only"] is True

    listed = client.get("/api/v1/memories/tokens").json()
    assert listed[0]["prefix"] == created["token"][:12]
    assert "token" not in listed[0]
    assert "hash" not in str(listed[0])


def test_read_only_token_can_search_but_not_save(client):
    created = _create(client, read_only=True)
    token = created["token"]

    assert _rpc(client, token, "initialize").status_code == 200
    search = _rpc(client, token, "tools/call", {"name": "memory_search", "arguments": {"query": "任意"}}).json()
    assert not search["result"].get("isError")

    save = _rpc(
        client, token, "tools/call", {"name": "memory_save", "arguments": {"content": "不该写进去"}}
    ).json()
    assert save["result"]["isError"] is True


def test_write_token_can_save(client):
    created = _create(client, read_only=False)
    token = created["token"]
    save = _rpc(
        client, token, "tools/call", {"name": "memory_save", "arguments": {"content": "终端写入的记忆"}}
    ).json()
    assert not save["result"].get("isError")
    page = client.get("/api/v1/memories").json()
    assert any("终端写入的记忆" in item["content"] for item in page["items"])


def test_revoked_token_is_rejected(client):
    created = _create(client)
    assert client.delete(f"/api/v1/memories/tokens/{created['id']}").status_code == 204
    assert _rpc(client, created["token"], "initialize").status_code == 401


def test_dedicated_workers_share_only_tenant_memory(client, agent):
    from fastapi.testclient import TestClient

    from app.memory_mcp_server import app

    token = _create(client, read_only=False)
    reader = _create(client, label="second-client")
    private = client.post(
        "/api/v1/memories",
        json={"content": "Private agent memory", "agent_id": agent["id"]},
    ).json()
    with TestClient(app) as first, TestClient(app) as second:
        assert first.get("/api/v1/memories/tokens").status_code == 404
        assert _rpc(first, token["token"], "initialize").status_code == 200
        assert _rpc(second, token["token"], "initialize").status_code == 200
        saved = _rpc(
            first,
            token["token"],
            "tools/call",
            {"name": "memory_save", "arguments": {"content": "Shared worker memory"}},
        )
        assert not saved.json()["result"].get("isError")
        found = _rpc(
            second,
            reader["token"],
            "tools/call",
            {"name": "memory_search", "arguments": {"query": "Shared worker memory"}},
        )
        assert "Shared worker memory" in found.json()["result"]["content"][0]["text"]
        for name, arguments in (
            ("memory_search", {"query": "Private agent memory"}),
            ("memory_get", {"id": private["id"]}),
        ):
            result = _rpc(second, reader["token"], "tools/call", {"name": name, "arguments": arguments})
            assert "Private agent memory" not in result.text
        selected = client.get("/api/v1/memories", params={"agent_id": agent["id"]}).json()
        assert [item["id"] for item in selected["items"]] == [private["id"]]
        assert client.delete(f"/api/v1/memories/tokens/{token['id']}").status_code == 204
        assert _rpc(first, token["token"], "initialize").status_code == 401
        assert _rpc(second, token["token"], "initialize").status_code == 401


def test_viewer_cannot_create_tokens(client, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/memories/tokens",
        json={"label": "x", "read_only": True},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_token_only_works_on_memory_mcp(client):
    """窄凭据：能调记忆 MCP，但不能拿来调别的 API。"""
    token = _create(client, read_only=False)["token"]

    assert _rpc(client, token, "initialize").status_code == 200

    for method, path in [
        ("get", "/api/v1/agents"),
        ("get", "/api/v1/memories"),
        ("post", "/api/v1/agents"),
    ]:
        response = getattr(client, method)(path, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 403, f"{method} {path} -> {response.status_code}"
