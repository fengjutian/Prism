"""MCP 的 streamable-http 传输：客户端、连接池、执行器与清单格式。

用一个本地假 MCP HTTP 服务器（标准库 ``http.server`` + 线程）当对端。它会
**轮流**用 ``application/json`` 与 ``text/event-stream``（SSE）回帧——真实
服务器的两种行为都常见，两种都必须能解析。

这里守的是三条线：

1. **协议**：initialize / tools/list / tools/call 都通，SSE 帧能解析；
2. **会话**：服务器在 initialize 的响应头里给 ``Mcp-Session-Id``，
   客户端必须把它带回去；
3. **连接**：改了 url 或 headers 必须重连，空闲的连接要回收。

另外守住清单格式：有 ``url`` 就没有 ``command``；两者都空是配错了。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from app.core.config import McpServerConfig, settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services.integrations.mcp_client import McpError, McpHttpClient
from app.services.integrations.mcp_pool import McpPool
from app.services.integrations.mcp_servers import list_mcp_servers, resolve_mcp_server
from app.services.tooling.tool_executor import execute_tool

MCP_TOOL_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------------------
# 假 MCP HTTP 服务器
# ---------------------------------------------------------------------------


class _State:
    """假服务器的共享状态：收到过的会话头、回过的帧格式。"""

    def __init__(self) -> None:
        # json / sse / alternate（轮流用两种格式回帧）
        self.mode = "json"
        self.count = 0
        self.session_headers: list[str | None] = []
        self.accept_headers: list[str | None] = []
        self.token_headers: list[str | None] = []
        self.requests: list[dict[str, Any]] = []
        self.sent_types: list[str] = []
        self.fail_status = 0
        self.base_url = ""


def _echo_tool() -> dict[str, Any]:
    return {
        "name": "echo",
        "description": "回显传入的文本",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    }


def _ping_tool() -> dict[str, Any]:
    return {
        "name": "ping",
        "description": "心跳",
        "inputSchema": {"type": "object", "properties": {}},
    }


def _call_result(payload: dict[str, Any]) -> dict[str, Any]:
    params = payload.get("params") or {}
    name = params.get("name")
    arguments = params.get("arguments") or {}
    if name == "boom":
        return {"content": [{"type": "text", "text": "remote failure"}], "isError": True}
    if name == "slow":
        time.sleep(float(arguments.get("seconds") or 6))
        return {"content": [{"type": "text", "text": "slow done"}]}
    return {"content": [{"type": "text", "text": str(arguments.get("text", ""))}]}


class _FakeMcpHandler(BaseHTTPRequestHandler):
    """把 streamable-http 的三种行为都做出来：JSON 回帧、SSE 回帧、会话 id。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        """静音：测试输出里不要服务器的访问日志。"""

    @property
    def state(self) -> _State:
        return self.server.state  # type: ignore[attr-defined]

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的约定
        state = self.state
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_status(400, b"bad json")
            return

        state.count += 1
        state.session_headers.append(self.headers.get("Mcp-Session-Id"))
        state.accept_headers.append(self.headers.get("Accept"))
        state.token_headers.append(self.headers.get("X-Token"))
        state.requests.append(payload)

        if state.fail_status:
            self._send_status(state.fail_status, b"server exploded")
            return

        method = payload.get("method")
        if method == "initialize":
            self._reply(
                payload,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "serverInfo": {"name": "fake", "version": "1"},
                },
                session_id="sess-1",
            )
            return
        if method == "notifications/initialized":
            self._send_status(202, b"")
            return
        if method == "tools/list":
            self._reply(payload, {"tools": [_echo_tool(), _ping_tool()]})
            return
        if method == "tools/call":
            self._reply(payload, _call_result(payload))
            return
        self._reply(payload, None, error={"code": -32601, "message": "Unknown tool"})

    def _reply(
        self,
        payload: dict[str, Any],
        result: Any,
        *,
        session_id: str | None = None,
        error: dict[str, Any] | None = None,
    ) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": payload.get("id")}
        if error is not None:
            message["error"] = error
        else:
            message["result"] = result
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")

        state = self.state
        use_sse = state.mode == "sse" or (state.mode == "alternate" and state.count % 2 == 0)
        if use_sse:
            state.sent_types.append("sse")
            frame = b"event: message\ndata: " + body + b"\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            if session_id:
                self.send_header("Mcp-Session-Id", session_id)
            self.send_header("Connection", "close")
            self.end_headers()
            self._write(frame)
            self.close_connection = True
            return

        state.sent_types.append("json")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if session_id:
            self.send_header("Mcp-Session-Id", session_id)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write(body)

    def _send_status(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write(body)

    def _write(self, data: bytes) -> None:
        try:
            self.wfile.write(data)
            self.wfile.flush()
        except OSError:
            # 客户端可能已经超时断开了：写不回去就算了，别把测试输出弄脏。
            pass


@pytest.fixture
def fake_mcp():
    """起一个本地假 MCP HTTP 服务器，测完关掉。"""
    state = _State()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FakeMcpHandler)
    httpd.state = state
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    state.base_url = f"http://{host}:{port}/mcp"
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture
def http_server_declared(fake_mcp, monkeypatch):
    """把假服务器声明成运维用 MCP_SERVERS 声明的服务器。"""
    monkeypatch.setattr(
        settings,
        "mcp_servers",
        {"remote": McpServerConfig(url=fake_mcp.base_url, timeout_seconds=20)},
    )
    return fake_mcp


@pytest.fixture
def local_pool(monkeypatch):
    """给执行器一个**本用例专属**的池。

    全局池的锁绑定在创建它的那个事件循环上；用例里用 ``asyncio.run`` 跑
    自己的循环，共用全局池会让后面的接口用例撞上「锁绑在别的循环上」。
    """
    pool = McpPool(idle_seconds=60)
    monkeypatch.setattr("app.services.tooling.tool_executor.get_mcp_pool", lambda: pool)
    return pool


def _client(fake_mcp, **kwargs) -> McpHttpClient:
    return McpHttpClient(url=fake_mcp.base_url, timeout=10, **kwargs)


def _http_config(fake_mcp, **overrides) -> McpServerConfig:
    payload: dict[str, Any] = {"url": fake_mcp.base_url, "timeout_seconds": 20}
    payload.update(overrides)
    return McpServerConfig(**payload)


def _mcp_tool(server: str, remote: str, *, timeout_seconds: float = 10.0) -> ToolDefinition:
    return ToolDefinition(
        name="mcp_remote",
        description="http 远程工具",
        input_schema={"type": "object"},
        timeout_seconds=timeout_seconds,
        execution_type="mcp",
        config={"server": server, "tool": remote},
    )


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


def test_http_client_initialize_list_and_call(fake_mcp):
    """JSON 回帧：initialize / tools/list / tools/call 都要通。"""
    fake_mcp.mode = "json"

    async def scenario():
        async with _client(fake_mcp) as client:
            tools = await client.list_tools()
            result = await client.call_tool("echo", {"text": "hello"})
            return client.server_info, tools, result

    info, tools, result = asyncio.run(scenario())

    assert info["name"] == "fake"
    assert {tool.name for tool in tools} == {"echo", "ping"}
    assert result.is_error is False
    assert result.text() == "hello"


def test_http_client_parses_sse_frames(fake_mcp):
    """SSE 回帧：``data:`` 行里的 JSON 必须被取出来。"""
    fake_mcp.mode = "sse"

    async def scenario():
        async with _client(fake_mcp) as client:
            tools = await client.list_tools()
            result = await client.call_tool("echo", {"text": "sse"})
            return tools, result

    tools, result = asyncio.run(scenario())

    assert {tool.name for tool in tools} == {"echo", "ping"}
    assert result.text() == "sse"
    assert "sse" in fake_mcp.sent_types


def test_http_client_handles_alternating_json_and_sse(fake_mcp):
    """轮流用两种格式回帧：两种都要能读。"""
    fake_mcp.mode = "alternate"

    async def scenario():
        async with _client(fake_mcp) as client:
            tools = await client.list_tools()
            result = await client.call_tool("echo", {"text": "mix"})
            return tools, result

    tools, result = asyncio.run(scenario())

    assert {tool.name for tool in tools} == {"echo", "ping"}
    assert result.text() == "mix"
    assert "json" in fake_mcp.sent_types
    assert "sse" in fake_mcp.sent_types


def test_session_id_is_sent_back_on_later_requests(fake_mcp):
    """服务器在 initialize 的响应头里给会话 id，之后的请求必须带回去。"""
    fake_mcp.mode = "json"

    async def scenario():
        async with _client(fake_mcp) as client:
            await client.list_tools()

    asyncio.run(scenario())

    # 第一个请求是 initialize（那时还没有会话 id），之后的必须带 sess-1
    assert fake_mcp.session_headers[0] is None
    assert "sess-1" in fake_mcp.session_headers[1:]


def test_declared_headers_and_accept_are_sent(fake_mcp):
    """清单声明的请求头要带上；Accept 必须同时认两种回帧格式。"""
    fake_mcp.mode = "json"

    async def scenario():
        async with _client(fake_mcp, headers={"X-Token": "tok-1"}) as client:
            await client.list_tools()

    asyncio.run(scenario())

    assert "tok-1" in fake_mcp.token_headers
    assert any(
        accept and "application/json" in accept and "text/event-stream" in accept
        for accept in fake_mcp.accept_headers
    )


def test_http_error_status_raises_mcp_error(fake_mcp):
    """HTTP 非 2xx ⇒ McpError。"""
    fake_mcp.fail_status = 500

    async def scenario():
        async with _client(fake_mcp) as client:
            await client.list_tools()

    with pytest.raises(McpError) as excinfo:
        asyncio.run(scenario())
    assert "500" in str(excinfo.value)


def test_connection_failure_raises_mcp_error():
    """连不上（没人监听）⇒ McpError，不是别的异常。"""

    async def scenario():
        async with McpHttpClient(url="http://127.0.0.1:1/mcp", timeout=2) as client:
            await client.list_tools()

    with pytest.raises(McpError):
        asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 连接池
# ---------------------------------------------------------------------------


def test_pool_reuses_one_http_client(fake_mcp):
    """同一个 http 服务器复用同一个客户端。"""
    config = _http_config(fake_mcp)

    async def scenario():
        pool = McpPool(idle_seconds=60)
        try:
            async with pool.session("remote", config, timeout=10) as first:
                await first.call_tool("echo", {"text": "a"})
            async with pool.session("remote", config, timeout=10) as second:
                await second.call_tool("echo", {"text": "b"})
            return first is second, pool.spawn_count
        finally:
            await pool.close_all()

    same, spawns = asyncio.run(scenario())

    assert same is True
    assert spawns == 1


def test_pool_reconnects_when_url_changes(fake_mcp):
    """改了 url ⇒ 不是同一条连接，必须重连。"""
    first_config = _http_config(fake_mcp)
    second_config = _http_config(fake_mcp, url=f"{fake_mcp.base_url}?v=2")

    async def scenario():
        pool = McpPool(idle_seconds=60)
        try:
            async with pool.session("remote", first_config, timeout=10) as first:
                await first.call_tool("echo", {"text": "a"})
            async with pool.session("remote", second_config, timeout=10) as second:
                await second.call_tool("echo", {"text": "b"})
            return first is second, pool.spawn_count
        finally:
            await pool.close_all()

    same, spawns = asyncio.run(scenario())

    assert same is False
    assert spawns == 2


def test_pool_reconnects_when_headers_change(fake_mcp):
    """改了请求头 ⇒ 不是同一条连接，必须重连。"""
    first_config = _http_config(fake_mcp)
    second_config = _http_config(fake_mcp, headers={"X-Token": "tok-2"})

    async def scenario():
        pool = McpPool(idle_seconds=60)
        try:
            async with pool.session("remote", first_config, timeout=10) as first:
                await first.call_tool("echo", {"text": "a"})
            async with pool.session("remote", second_config, timeout=10) as second:
                await second.call_tool("echo", {"text": "b"})
            return first is second, pool.spawn_count
        finally:
            await pool.close_all()

    same, spawns = asyncio.run(scenario())

    assert same is False
    assert spawns == 2


def test_pool_recycles_idle_http_client(fake_mcp):
    """空闲回收后重新建客户端（http 客户端不关会漏连接）。"""
    config = _http_config(fake_mcp)

    async def scenario():
        pool = McpPool(idle_seconds=0)  # 立即视为过期
        try:
            async with pool.session("remote", config, timeout=10) as first:
                await first.call_tool("echo", {"text": "a"})
            async with pool.session("remote", config, timeout=10) as second:
                await second.call_tool("echo", {"text": "b"})
            return first is second, pool.spawn_count
        finally:
            await pool.close_all()

    same, spawns = asyncio.run(scenario())

    assert same is False
    assert spawns == 2


# ---------------------------------------------------------------------------
# 执行器
# ---------------------------------------------------------------------------


def test_executor_runs_http_tool_over_the_governance_chain(client, agent, http_server_declared):
    """走 http 传输的工具调用成功，且完整经过注册表 → 策略 → 审计。"""
    created = client.post(
        "/api/v1/tools",
        json={
            "name": "mcp_remote",
            "description": "http 回显",
            "input_schema": MCP_TOOL_SCHEMA,
            "execution_type": "mcp",
            "config": {"server": "remote", "tool": "echo"},
        },
    )
    assert created.status_code == 201, created.text

    allowed = client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "mcp_remote",
            "effect": "allow",
            "priority": 100,
        },
    )
    assert allowed.status_code == 201, allowed.text

    body = client.post(
        f"/api/v1/agents/{agent['id']}/tools/mcp_remote/invoke",
        json={"arguments": {"text": "hello"}},
    ).json()

    assert body["status"] == "succeeded", body
    assert body["result"]["text"] == "hello"


def test_egress_denial_precedes_connection_pool(http_server_declared, monkeypatch):
    monkeypatch.setattr(settings, "data_egress_enabled", True)
    monkeypatch.setattr(settings, "data_egress_allowlist", {})

    def unexpected_pool():
        pytest.fail("Denied MCP request reached the connection pool")

    monkeypatch.setattr("app.services.tooling.tool_executor.get_mcp_pool", unexpected_pool)
    with pytest.raises(AppError) as denied:
        asyncio.run(execute_tool(_mcp_tool("remote", "echo"), {"text": "test payload"}))
    assert denied.value.code == ErrorCode.POLICY_DENIED


def test_remote_is_error_maps_to_502(http_server_declared, local_pool):
    """远端 isError ⇒ 502（治理链不变）。"""
    tool = _mcp_tool("remote", "boom")

    async def scenario():
        try:
            await execute_tool(tool, {})
        finally:
            await local_pool.close_all()

    with pytest.raises(AppError) as excinfo:
        asyncio.run(scenario())

    assert excinfo.value.status_code == 502
    assert excinfo.value.code == ErrorCode.TOOL_EXECUTION_FAILED


def test_http_timeout_maps_to_504(http_server_declared, local_pool):
    """远端不返回 ⇒ 超时 ⇒ 504。"""
    tool = _mcp_tool("remote", "slow", timeout_seconds=2.0)

    async def scenario():
        try:
            await execute_tool(tool, {"seconds": 6})
        finally:
            await local_pool.close_all()

    with pytest.raises(AppError) as excinfo:
        asyncio.run(scenario())

    assert excinfo.value.status_code == 504
    assert excinfo.value.code == ErrorCode.TOOL_TIMEOUT


def test_http_500_maps_to_mcp_error(http_server_declared, local_pool):
    """HTTP 500 ⇒ McpError ⇒ 502 MCP_ERROR。"""
    http_server_declared.fail_status = 500
    tool = _mcp_tool("remote", "echo")

    async def scenario():
        try:
            await execute_tool(tool, {"text": "hi"})
        finally:
            await local_pool.close_all()

    with pytest.raises(AppError) as excinfo:
        asyncio.run(scenario())

    assert excinfo.value.status_code == 502
    assert excinfo.value.code == ErrorCode.MCP_ERROR


# ---------------------------------------------------------------------------
# 清单格式
# ---------------------------------------------------------------------------


def _write_manifest(directory: Path, name: str, payload: dict[str, Any]) -> None:
    entry = directory / name
    entry.mkdir(parents=True, exist_ok=True)
    (entry / "mcp.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def managed_dir(tmp_path, monkeypatch):
    """受管目录：平台超管从市场装进来的服务器落在这里。"""
    managed = tmp_path / "managed"
    managed.mkdir()
    monkeypatch.setattr(settings, "mcp_server_dir", str(managed))
    monkeypatch.setattr(settings, "mcp_servers", {})
    return managed


def test_http_manifest_is_accepted(managed_dir):
    """受管目录里的 mcp.json：有 url 就没有 command。"""
    _write_manifest(
        managed_dir,
        "remote",
        {
            "name": "remote",
            "url": "https://example.test/mcp",
            "headers": {"Authorization": "Bearer secret-value"},
            "timeout_seconds": 30,
        },
    )

    spec = resolve_mcp_server("remote")

    assert spec is not None
    assert spec.transport == "http"
    assert spec.url == "https://example.test/mcp"
    assert spec.command == ""
    # 请求头是凭据：对外只给名
    read = spec.to_read()
    assert read["header_keys"] == ["Authorization"]
    assert "secret-value" not in json.dumps(read, ensure_ascii=False)


def test_manifest_without_command_and_url_is_skipped(managed_dir):
    """command 与 url 都空是配错了：这条清单被跳过，不拖垮整个列表。"""
    _write_manifest(managed_dir, "broken", {"name": "broken", "description": "没写传输方式"})
    _write_manifest(managed_dir, "good", {"name": "good", "url": "https://example.test/mcp"})

    assert [spec.name for spec in list_mcp_servers()] == ["good"]


def test_env_server_without_command_and_url_is_skipped(monkeypatch):
    """环境变量来源也一样：配错的跳过，列表接口不许 500。"""
    monkeypatch.setattr(
        settings,
        "mcp_servers",
        {"broken": McpServerConfig(), "good": McpServerConfig(url="https://example.test/mcp")},
    )

    names = [spec.name for spec in list_mcp_servers()]

    assert names == ["good"]
    assert resolve_mcp_server("broken") is None


def test_env_server_transport_is_http(monkeypatch):
    """url 非空 ⇒ http；否则 stdio。"""
    monkeypatch.setattr(
        settings,
        "mcp_servers",
        {
            "remote": McpServerConfig(url="https://example.test/mcp"),
            "local": McpServerConfig(command="python"),
        },
    )

    specs = {spec.name: spec for spec in list_mcp_servers()}

    assert specs["remote"].transport == "http"
    assert specs["local"].transport == "stdio"
