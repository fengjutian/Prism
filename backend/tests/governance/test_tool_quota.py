"""按工具调用次数配额。"""

from __future__ import annotations


def _invoke(client, agent_id: str, tool: str = "echo", text: str = "hi") -> dict:
    response = client.post(
        f"/api/v1/agents/{agent_id}/tools/{tool}/invoke",
        json={"arguments": {"text": text}},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _set_limit(client, **overrides) -> dict:
    payload = {
        "scope_type": "global",
        "scope_id": "",
        "tool_name": "echo",
        "window_kind": "day",
        "limit_calls": 1,
    }
    payload.update(overrides)
    response = client.post("/api/v1/gateway/tool-quota/limits", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_limit_blocks_second_call(client, agent, allow_echo):
    _set_limit(client)

    first = _invoke(client, agent["id"])
    assert first["status"] == "succeeded"

    second = _invoke(client, agent["id"])
    assert second["status"] == "denied"
    assert second["allowed"] is False
    assert second["error_code"] == "quota_exceeded"


def test_specific_tool_overrides_wildcard(client, agent, allow_echo):
    """同一作用域里，具体工具的限额覆盖 `*`。"""
    _set_limit(client, tool_name="*", limit_calls=5)
    _set_limit(client, tool_name="echo", limit_calls=1)

    assert _invoke(client, agent["id"])["status"] == "succeeded"
    assert _invoke(client, agent["id"])["error_code"] == "quota_exceeded"


def test_more_specific_scope_wins(client, agent, allow_echo):
    """agent 作用域比 global 更具体，先命中。"""
    _set_limit(client, scope_type="global", tool_name="echo", limit_calls=5)
    _set_limit(
        client,
        scope_type="agent",
        scope_id=agent["id"],
        tool_name="echo",
        limit_calls=1,
    )

    assert _invoke(client, agent["id"])["status"] == "succeeded"
    assert _invoke(client, agent["id"])["error_code"] == "quota_exceeded"


def test_wildcard_tool_limit(client, agent, allow_echo):
    _set_limit(client, tool_name="*", limit_calls=1)
    assert _invoke(client, agent["id"])["status"] == "succeeded"
    assert _invoke(client, agent["id"])["error_code"] == "quota_exceeded"


def test_hour_window_independent_from_day(client, agent, allow_echo):
    _set_limit(client, window_kind="day", limit_calls=10)
    _set_limit(client, window_kind="hour", limit_calls=1)
    assert _invoke(client, agent["id"])["status"] == "succeeded"
    assert _invoke(client, agent["id"])["error_code"] == "quota_exceeded"


def test_status_endpoint_reports_usage(client, agent, allow_echo):
    _set_limit(client, limit_calls=3)
    _invoke(client, agent["id"])

    response = client.get("/api/v1/gateway/tool-quota", params={"tool_name": "echo"})
    assert response.status_code == 200
    statuses = response.json()
    assert statuses
    assert statuses[0]["limit_calls"] == 3
    assert statuses[0]["consumed_calls"] == 1


def test_limit_crud(client):
    created = _set_limit(client, tool_name="echo", limit_calls=2)
    listed = client.get("/api/v1/gateway/tool-quota/limits")
    assert listed.status_code == 200
    assert any(row["id"] == created["id"] for row in listed.json())

    deleted = client.delete(f"/api/v1/gateway/tool-quota/limits/{created['id']}")
    assert deleted.status_code == 204

    # 删除后不再受限
    assert (
        client.get("/api/v1/gateway/tool-quota/limits").json() == []
    )


def test_denied_call_does_not_consume_quota(client, agent, allow_echo):
    """策略拒绝的调用不扣次数：它根本没有执行。"""
    _set_limit(client, limit_calls=1)
    # 未放行的工具（没有 policy 规则）被拒
    denied = client.post(
        f"/api/v1/agents/{agent['id']}/tools/unknown_tool/invoke",
        json={"arguments": {}},
    )
    assert denied.status_code == 200
    assert denied.json()["status"] == "denied"

    assert _invoke(client, agent["id"])["status"] == "succeeded"
    assert _invoke(client, agent["id"])["error_code"] == "quota_exceeded"
