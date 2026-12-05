from tests.knowledge.test_memory import CapturingProvider, _use


def test_agent_mcp_publication_and_tenant_isolation(client, agent, make_key, tenant_key, monkeypatch):
    _use(monkeypatch, CapturingProvider())
    headers = {"Authorization": f"Bearer {make_key('admin')}"}
    other_headers = {"Authorization": f"Bearer {tenant_key('mcp-isolation')}"}
    tool_name = f"agent_{agent['id']}"

    def rpc(method, params=None, request_headers=headers):
        response = client.post(
            "/api/v1/mcp/agents",
            headers=request_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": method,
                "params": params or {},
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    assert all(tool["name"] != tool_name for tool in rpc("tools/list")["result"]["tools"])
    enabled = client.put(
        f"/api/v1/agents/{agent['id']}/mcp",
        json={"enabled": True},
        headers=headers,
    )
    assert enabled.status_code == 200
    assert any(tool["name"] == tool_name for tool in rpc("tools/list")["result"]["tools"])
    assert client.get(f"/api/v1/agents/{agent['id']}/mcp", headers=headers).json() == {"enabled": True}
    test = client.post(f"/api/v1/agents/{agent['id']}/mcp/test", json={"content": "Hello"}, headers=headers)
    assert test.status_code == 200
    assert test.json()["assistant_message"]["content"]
    args = {"name": tool_name, "arguments": {"prompt": "Hello"}}
    assert "error" in rpc("tools/call", args, other_headers)
    assert "isError" not in rpc("tools/call", args)["result"]
