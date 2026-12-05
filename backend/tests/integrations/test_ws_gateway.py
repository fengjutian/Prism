"""WebSocket 网关：握手鉴权、Origin 校验、帧格式与断开语义。

口径与 `tests/conversations/test_sse_resume.py` 一致：断开后运行仍要跑完，
所以这里查的是 run 的最终状态，而不是连接还在不在。
"""

import time

import pytest
from fastapi import WebSocketDisconnect

# main.py 的 `include_router(ws_router)` 由主线接入；这里先兜底挂上，
# 否则本文件的用例全部 404。已挂上时不重复注册。
from app.api.v1.integrations.ws import router as ws_router
from app.core.config import settings
from app.main import app

if not any(getattr(route, "path", "").startswith("/api/v1/ws/") for route in app.routes):
    app.include_router(ws_router)


@pytest.fixture
def ws_enabled(monkeypatch):
    """WS 网关默认关（`settings.ws_enabled`），用例里显式打开。"""
    monkeypatch.setattr(settings, "ws_enabled", True)
    return True


def stream_url(token: str | None, conversation_id: str) -> str:
    query = f"conversation_id={conversation_id}"
    if token is not None:
        query = f"token={token}&{query}"
    return f"/api/v1/ws/stream?{query}"


def events_url(token: str | None, run_id: str, after: int | None = None) -> str:
    query = f"token={token}" if token is not None else ""
    if after is not None:
        query = f"{query}&after={after}"
    return f"/api/v1/ws/runs/{run_id}/events?{query}"


def wait_for_run(client, run_id: str, *, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/v1/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError("运行超时未结束")


def drain(ws, *, stop_on=("completed", "error")) -> list[dict]:
    """一直读到终态帧为止。"""
    frames: list[dict] = []
    while True:
        frame = ws.receive_json()
        frames.append(frame)
        if frame.get("type") in stop_on:
            return frames


# ---------------------------------------------------------------------------
# 握手：开关 / 凭据 / Origin
# ---------------------------------------------------------------------------


def test_disabled_gateway_rejects_handshake(client, conversation, make_key):
    """开关关闭时直接关连接，不抛异常。"""
    token = make_key("admin")
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(stream_url(token, conversation["id"])),
    ):
        pass
    assert exc.value.code == 1008


def test_conversation_rule_denies_stream_and_run_replay(client, conversation, ws_enabled, make_key):
    conversation_id = conversation["id"]
    reply = client.post(f"/api/v1/conversations/{conversation_id}/messages", json={"content": "hello"})
    assert reply.status_code == 200, reply.text
    rule = client.post(
        "/api/v1/abac/rules",
        json={
            "name": "deny conversation access",
            "resource_type": "conversation",
            "action": "read",
            "effect": "deny",
            "match": {"id": conversation_id},
        },
    )
    assert rule.status_code == 201, rule.text
    token = make_key("developer")
    for url in (stream_url(token, conversation_id), events_url(token, reply.json()["run_id"])):
        with (
            pytest.raises(WebSocketDisconnect) as exc,
            client.websocket_connect(url),
        ):
            pytest.fail("Unauthorized WebSocket connection was accepted")
        assert exc.value.code == 4403


def test_handshake_without_token_is_rejected(client, conversation, ws_enabled):
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(stream_url(None, conversation["id"])),
    ):
        pass
    assert exc.value.code == 1008


def test_handshake_with_invalid_token_is_rejected(client, conversation, ws_enabled):
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(stream_url("oak_not_a_real_key", conversation["id"])),
    ):
        pass
    assert exc.value.code == 1008


def test_handshake_rejects_foreign_origin(client, conversation, make_key, ws_enabled):
    """任意站点不能对本机 WS 发起连接。"""
    token = make_key("admin")
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(
            stream_url(token, conversation["id"]), headers={"origin": "http://evil.example.com"}
        ),
    ):
        pass
    assert exc.value.code == 1008


def test_handshake_accepts_allowed_origin(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(
        stream_url(token, conversation["id"]), headers={"origin": "http://localhost:5173"}
    ) as ws:
        ws.send_json({"type": "message", "content": "你好"})
        assert ws.receive_json()["type"] == "run.started"


def test_viewer_role_is_rejected(client, conversation, make_key, ws_enabled):
    """viewer 没有 write:agents，连主通道都进不去。"""
    token = make_key("viewer")
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(stream_url(token, conversation["id"])),
    ):
        pass
    assert exc.value.code == 4403


def test_cross_tenant_conversation_is_not_found(client, conversation, tenant_key, ws_enabled):
    """跨租户会话按「不存在」处理，不泄露存在性。"""
    token = tenant_key("other-tenant", "admin")
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(stream_url(token, conversation["id"])),
    ):
        pass
    assert exc.value.code == 4404


# ---------------------------------------------------------------------------
# 帧格式
# ---------------------------------------------------------------------------


def test_handshake_with_token_receives_run_started(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_json({"type": "message", "content": "你好"})
        frame = ws.receive_json()
        assert frame["type"] == "run.started"
        assert frame["run_id"]
        # seq 是自造的续传游标
        assert frame["seq"] == 1


def test_stream_delivers_delta_then_completed(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_json({"type": "message", "content": "你好"})
        frames = drain(ws)

    types = [frame["type"] for frame in frames]
    assert types[0] == "run.started"
    assert "delta" in types
    assert types[-1] == "completed"
    # seq 逐帧自增
    assert [frame["seq"] for frame in frames] == list(range(1, len(frames) + 1))


def test_malformed_frame_keeps_connection_alive(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_text("not json at all")
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["code"] == "validation_error"

        # 连接还能继续用
        ws.send_json({"type": "message", "content": "你好"})
        assert ws.receive_json()["type"] == "run.started"


def test_unsupported_frame_type_is_reported(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_json({"type": "nope"})
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["code"] == "validation_error"


# ---------------------------------------------------------------------------
# 断开语义
# ---------------------------------------------------------------------------


def test_run_survives_client_disconnect(client, conversation, make_key, ws_enabled):
    """断开只退订、不取消运行：运行照样跑完并落库。"""
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_json({"type": "message", "content": "你好"})
        frame = ws.receive_json()
        assert frame["type"] == "run.started"
        run_id = frame["run_id"]

    run = wait_for_run(client, run_id)
    assert run["status"] == "succeeded"
    assert run["error_code"] is None


def test_messages_are_persisted_after_disconnect(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_json({"type": "message", "content": "你好"})
        run_id = ws.receive_json()["run_id"]

    wait_for_run(client, run_id)
    history = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    assert history["total"] == 2
    assert history["items"][1]["role"] == "assistant"


# ---------------------------------------------------------------------------
# 已存在运行的订阅
# ---------------------------------------------------------------------------


def test_run_events_endpoint_replays_persisted_events(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_json({"type": "message", "content": "你好"})
        run_id = ws.receive_json()["run_id"]
    wait_for_run(client, run_id)

    with client.websocket_connect(events_url(token, run_id)) as ws:
        frames = drain(ws, stop_on=("stream.end",))

    types = [frame["type"] for frame in frames]
    assert types[0] == "run.started"
    assert "completed" in types
    assert types[-1] == "stream.end"
    # 回放通道的 seq 是落库序号
    assert frames[-1]["seq"] >= 1


def test_run_events_endpoint_honours_after_cursor(client, conversation, make_key, ws_enabled):
    token = make_key("admin")
    with client.websocket_connect(stream_url(token, conversation["id"])) as ws:
        ws.send_json({"type": "message", "content": "你好"})
        run_id = ws.receive_json()["run_id"]
    wait_for_run(client, run_id)

    with client.websocket_connect(events_url(token, run_id, after=1)) as ws:
        frames = drain(ws, stop_on=("stream.end",))

    # 游标之后才开始：不会重复第一条
    assert frames[0]["seq"] > 1


def test_run_events_endpoint_rejects_unknown_run(client, make_key, ws_enabled):
    token = make_key("admin")
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(events_url(token, "run_missing")),
    ):
        pass
    assert exc.value.code == 4404


def test_run_events_endpoint_requires_authentication(client, make_key, ws_enabled):
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(events_url(None, "run_missing")),
    ):
        pass
    assert exc.value.code == 1008
