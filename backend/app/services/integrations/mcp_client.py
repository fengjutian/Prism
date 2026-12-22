"""最小 MCP 客户端（stdio 与 streamable-http 两种传输）。

MCP 的 stdio 传输是「每行一个 JSON-RPC 2.0 消息」，所以这里只需处理换行分帧
和按 id 匹配响应。刻意保持最小：

- 只实现本项目用到的 `tools/list` 与 `tools/call`；
- 每次调用起一个进程、用完即关（简单可靠；进程池是后续的性能优化）；
- 读超时在客户端兜底，整体超时由上层用 `asyncio.wait_for` 控制；
- 服务器 stderr 直接丢弃，避免管道写满导致死锁；
- 子进程**拿不到宿主的全部环境变量**：只给系统白名单、运维点名的变量，
  和服务器自己声明的 env（见 `build_subprocess_env`）。

**streamable-http**（`McpHttpClient`）是同一条 MCP 协议的第二种传输：客户端
把 JSON-RPC 请求 POST 给服务器，服务器用 `application/json` 或
`text/event-stream`（SSE）回帧。它与 `McpStdioClient` **接口对齐**
（`start` / `list_tools` / `call_tool` / `close`），所以连接池与执行器
不用关心底下是哪一种传输。

两种传输都要守住同一条安全立场：**URL 与请求头只能由运维通过环境变量声明，
或由平台超管从市场装进受管目录**——没有任何接口能写入它们。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module
from typing import Any, Protocol

import httpx

from app.core.config import settings

_load_hosted = partial(import_module, "app.services.connectors.hosted")


logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"
_CLOSE_TIMEOUT = 5.0

# 子进程允许继承的宿主环境变量白名单。
#
# **刻意不传整个 os.environ**：MCP 服务器是第三方进程，继承全部宿主环境
# 等于把数据库连接串、模型密钥带进去（插件那边早就隔离了，见
# `app/services/integrations/plugins.py` 的 `_plugin_env`）。白名单只保留「程序跑起来
# 必需」的那几个。
#
# PATH **必须**在里面：POSIX 上 subprocess 用传入 env 里的 PATH 解析
# 可执行文件，去掉它 `python` 就找不到了。
SYSTEM_ENV_ALLOWLIST = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "LANG",
    "LC_ALL",
)


def inherit_env_names() -> list[str]:
    """运维在 ``MCP_INHERIT_ENV`` 里点名的、允许传给子进程的宿主环境变量。"""
    raw = (settings.mcp_inherit_env or "").strip()
    return [item.strip() for item in raw.split(",") if item.strip()]


def build_subprocess_env(declared: dict[str, str] | None = None) -> dict[str, str]:
    """拼 MCP 子进程的环境变量。

    三层，优先级从低到高：

    1. 内置系统白名单（PATH 等运行程序必需的少数几个）；
    2. ``MCP_INHERIT_ENV`` 里点名的宿主变量；
    3. 服务器清单自己声明的 ``env``。

    **其余宿主环境变量一律不传。**
    """
    env: dict[str, str] = {}
    for key in SYSTEM_ENV_ALLOWLIST:
        value = os.environ.get(key)
        if value:
            env[key] = value
    for key in inherit_env_names():
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    for key, value in (declared or {}).items():
        env[str(key)] = str(value)
    return env


class McpError(Exception):
    """MCP 协议层或传输层错误。"""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class McpTool:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class McpCallResult:
    content: list[dict[str, Any]] = field(default_factory=list)
    is_error: bool = False

    def text(self) -> str:
        parts: list[str] = []
        for item in self.content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "\n".join(parts)


def _parse_tools(result: dict[str, Any]) -> list[McpTool]:
    """把 ``tools/list`` 的结果解析成工具列表（没有名字的条目直接跳过）。"""
    raw_tools = result.get("tools") or []
    tools: list[McpTool] = []
    for raw in raw_tools:
        name = raw.get("name")
        if not name:
            continue
        tools.append(
            McpTool(
                name=str(name),
                description=str(raw.get("description") or ""),
                input_schema=raw.get("inputSchema") or {"type": "object"},
            )
        )
    return tools


def _parse_call_result(result: dict[str, Any]) -> McpCallResult:
    """把 ``tools/call`` 的结果解析成调用结果。"""
    content = result.get("content")
    if not isinstance(content, list):
        content = [{"type": "text", "text": "" if content is None else str(content)}]
    return McpCallResult(content=content, is_error=bool(result.get("isError")))


class McpStdioClient:
    def __init__(
        self,
        *,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._command = command
        self._args = list(args or [])
        self._env = dict(env or {})
        self._timeout = timeout
        self._process: asyncio.subprocess.Process | None = None
        self._next_id = 0
        self.server_info: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def __aenter__(self) -> McpStdioClient:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def start(self) -> None:
        environment = build_subprocess_env(self._env)
        try:
            self._process = await asyncio.create_subprocess_exec(
                self._command,
                *self._args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=environment,
            )
        except OSError as exc:
            raise McpError(f"无法启动 MCP 服务器 {self._command}: {exc}") from exc

        await self._initialize()

    async def close(self) -> None:
        process = self._process
        self._process = None
        if process is None or process.returncode is not None:
            return

        if process.stdin is not None and not process.stdin.is_closing():
            process.stdin.close()
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=_CLOSE_TIMEOUT)
        except TimeoutError:
            logger.warning("MCP server did not exit in time, killing it")
            process.kill()
            await process.wait()

    def is_alive(self) -> bool:
        """子进程还在不在（连接池用它决定要不要重建连接）。"""
        process = self._process
        return process is not None and process.returncode is None

    async def _initialize(self) -> None:
        result = await self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "agent-os", "version": "0.1"},
            },
        )
        self.server_info = result.get("serverInfo") or {}
        await self._notify("notifications/initialized")

    # ------------------------------------------------------------------
    # 能力
    # ------------------------------------------------------------------

    async def list_tools(self) -> list[McpTool]:
        return _parse_tools(await self._request("tools/list", {}))

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> McpCallResult:
        result = await self._request("tools/call", {"name": name, "arguments": arguments})
        return _parse_call_result(result)

    # ------------------------------------------------------------------
    # 传输
    # ------------------------------------------------------------------

    async def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = self._next_id = self._next_id + 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        await self._send(payload)

        while True:
            message = await self._read_message()
            if message.get("id") != request_id:
                # 服务器主动推送的通知，忽略即可
                continue
            error = message.get("error")
            if error:
                raise McpError(
                    str(error.get("message") or "MCP 返回错误"),
                    code=error.get("code") if isinstance(error.get("code"), int) else None,
                )
            result = message.get("result")
            return result if isinstance(result, dict) else {}

    async def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        await self._send(payload)

    async def _send(self, payload: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise McpError("MCP 连接未建立")
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        process.stdin.write(line.encode("utf-8"))
        await process.stdin.drain()

    async def _read_message(self) -> dict[str, Any]:
        process = self._process
        if process is None or process.stdout is None:
            raise McpError("MCP 连接未建立")

        try:
            line = await asyncio.wait_for(process.stdout.readline(), timeout=self._timeout)
        except TimeoutError as exc:
            raise McpError("等待 MCP 响应超时") from exc

        if not line:
            raise McpError("MCP 服务器已关闭输出")
        try:
            text = line.decode("utf-8") if isinstance(line, bytes) else line
        except UnicodeDecodeError as exc:
            # MCP 的 stdio 传输要求 UTF-8；Windows 上 Python 子进程默认 cp936，
            # 这类问题会以「看不懂的字节」出现，这里给出可诊断的错误。
            raise McpError("MCP 返回了非 UTF-8 数据（服务器可能没有设置输出编码）") from exc
        try:
            message = json.loads(text)
        except json.JSONDecodeError as exc:
            raise McpError("MCP 返回了非法 JSON") from exc
        if not isinstance(message, dict):
            raise McpError("MCP 返回的消息不是对象")
        return message


# ---------------------------------------------------------------------------
# streamable-http 传输
# ---------------------------------------------------------------------------

# 会话头：服务器在 initialize 的响应头里给，之后每个请求都要带回去。
SESSION_HEADER = "Mcp-Session-Id"
# 服务器回帧的两种格式，两种都要认。
JSON_CONTENT_TYPE = "application/json"
SSE_CONTENT_TYPE = "text/event-stream"


class McpTransportConfig(Protocol):
    """能决定传输的最小配置面。

    ``McpServerConfig``（环境变量来源）与 ``McpServerSpec``（清单来源）
    字段同名，所以同一个函数都能处理它们。

    这里写成**只读属性**而不是普通属性：``McpServerSpec`` 是 ``frozen=True``
    的 dataclass，它的字段只可读；协议里声明成可写的话，实现了协议的冻结对象
    反而不满足协议（调用方被允许赋值，冻结对象做不到）。``build_client``
    只读这几个字段，所以只读才是真实契约。
    """

    @property
    def command(self) -> str: ...

    @property
    def args(self) -> list[str]: ...

    @property
    def env(self) -> dict[str, str]: ...

    @property
    def url(self) -> str: ...

    @property
    def headers(self) -> dict[str, str]: ...


class McpHttpClient:
    """MCP 的 streamable-http 客户端。

    与 :class:`McpStdioClient` **接口对齐**（``start`` / ``list_tools`` /
    ``call_tool`` / ``close``），所以连接池与执行器不用改调用方式。

    要点：

    - 每个请求都是一次 ``POST {url}``，body 是**单个** JSON-RPC 请求；
    - 响应可能是 ``application/json``，也可能是 ``text/event-stream``（SSE），
      两种都要能解析（SSE 的载荷在 ``data:`` 行里）；
    - 服务器可能在 ``initialize`` 的响应头里给 ``Mcp-Session-Id``，
      之后每个请求都要带回去；
    - **不做 OAuth**：鉴权只支持清单里静态声明的请求头。
    """

    def __init__(
        self,
        *,
        url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._url = url.strip()
        self._headers = {str(key): str(value) for key, value in (headers or {}).items()}
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._session_id: str | None = None
        self._next_id = 0
        self.server_info: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def __aenter__(self) -> McpHttpClient:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def start(self) -> None:
        if not self._url:
            raise McpError("MCP HTTP 传输缺少 url")
        # 一个连接一个自己的 client：连接池按配置指纹复用它，配置一改就换一个。
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(self._timeout))
        await self._initialize()

    async def close(self) -> None:
        client = self._client
        self._client = None
        self._session_id = None
        if client is None:
            return
        try:
            await client.aclose()
        except Exception:  # pragma: no cover - 关闭失败不该影响调用方
            logger.debug("mcp http client close failed", exc_info=True)

    def is_alive(self) -> bool:
        """连接还在不在（连接池用它决定要不要重建连接）。"""
        client = self._client
        return client is not None and not client.is_closed

    # ------------------------------------------------------------------
    # 能力
    # ------------------------------------------------------------------

    async def list_tools(self) -> list[McpTool]:
        return _parse_tools(await self._request("tools/list", {}))

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> McpCallResult:
        result = await self._request("tools/call", {"name": name, "arguments": arguments})
        return _parse_call_result(result)

    # ------------------------------------------------------------------
    # 传输
    # ------------------------------------------------------------------

    async def _initialize(self) -> None:
        result = await self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "agent-os", "version": "0.1"},
            },
        )
        self.server_info = result.get("serverInfo") or {}
        await self._notify("notifications/initialized")

    async def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = self._next_id = self._next_id + 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        message = await self._post(payload, request_id=request_id)

        error = message.get("error")
        if error:
            raise McpError(
                str(error.get("message") or "MCP 返回错误"),
                code=error.get("code") if isinstance(error.get("code"), int) else None,
            )
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    async def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        # 通知没有响应：服务器回 202 / 空 body 都算成功。
        await self._post(payload, request_id=None)

    async def _post(self, payload: dict[str, Any], *, request_id: int | None) -> dict[str, Any]:
        """发一个 JSON-RPC 请求并取回对应的响应消息。

        ``request_id`` 为 None 表示通知：没有响应可读，直接返回空字典。
        """
        client = self._client
        if client is None:
            raise McpError("MCP 连接未建立")

        try:
            async with client.stream("POST", self._url, headers=self._request_headers(), json=payload) as response:
                self._remember_session(response)
                if response.status_code >= 400:
                    body = await response.aread()
                    raise McpError(
                        f"MCP HTTP 请求失败（HTTP {response.status_code}）：{_snippet(body)}",
                        code=response.status_code,
                    )
                if request_id is None:
                    # 通知：没有 JSON-RPC 响应，body 不用读。
                    return {}
                content_type = response.headers.get("content-type", "").lower()
                if SSE_CONTENT_TYPE in content_type:
                    async for message in _iter_sse_messages(response):
                        # 服务器主动推的通知没有 id，只认自己那条。
                        if message.get("id") == request_id:
                            return message
                    raise McpError("MCP 的 SSE 响应里没有对应的请求响应")
                body = await response.aread()
        except httpx.TimeoutException as exc:
            raise McpError(f"MCP HTTP 请求超时（{self._timeout:g}s）") from exc
        except httpx.HTTPError as exc:
            raise McpError(f"MCP HTTP 请求失败：{exc}") from exc

        message = _load_message(body)
        if message.get("id") != request_id:
            raise McpError("MCP 响应的 id 与请求对不上")
        return message

    def _request_headers(self) -> dict[str, str]:
        """请求头：MCP 要求的两个头 + 清单声明的头 + 会话 id。"""
        headers = {
            "Content-Type": JSON_CONTENT_TYPE,
            "Accept": f"{JSON_CONTENT_TYPE}, {SSE_CONTENT_TYPE}",
        }
        headers.update(self._headers)
        if self._session_id:
            headers[SESSION_HEADER] = self._session_id
        return headers

    def _remember_session(self, response: httpx.Response) -> None:
        """记住服务器给的会话 id，之后每个请求都带回去。"""
        session_id = response.headers.get(SESSION_HEADER)
        if session_id:
            self._session_id = session_id


async def _iter_sse_messages(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """从一个 SSE 响应里逐帧取出 JSON-RPC 消息。

    SSE 的帧长这样::

        event: message
        data: {"jsonrpc":"2.0","id":1,"result":{...}}

    ``data:`` 行可能有多个（拼起来才是一份 JSON），空行表示一帧结束。
    """
    data_lines: list[str] = []
    async for line in response.aiter_lines():
        if not line:
            message = _sse_payload(data_lines)
            data_lines = []
            if message is not None:
                yield message
            continue
        if line.startswith(":"):
            continue  # 注释行（心跳）
        if line.startswith("data:"):
            data_lines.append(line[len("data:") :].lstrip())
    # 流结束时可能没有最后的空行：剩下的也算一帧。
    message = _sse_payload(data_lines)
    if message is not None:
        yield message


def _sse_payload(data_lines: list[str]) -> dict[str, Any] | None:
    """把一帧 SSE 的 data 行拼成 JSON-RPC 消息；不是合法 JSON 就跳过。"""
    if not data_lines:
        return None
    raw = "\n".join(data_lines)
    try:
        message = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("MCP 的 SSE 帧不是合法 JSON，已跳过")
        return None
    return message if isinstance(message, dict) else None


def _load_message(body: bytes) -> dict[str, Any]:
    """把响应体解析成一条 JSON-RPC 消息。"""
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise McpError("MCP 返回了非法 JSON") from exc
    if not isinstance(message, dict):
        raise McpError("MCP 返回的消息不是对象")
    return message


def _snippet(body: bytes, limit: int = 200) -> str:
    """错误响应体的摘要（别把整个响应体塞进错误消息里）。"""
    return body.decode("utf-8", errors="replace").strip()[:limit]


class McpClient(Protocol):
    async def start(self) -> None: ...

    async def close(self) -> None: ...

    def is_alive(self) -> bool: ...

    async def list_tools(self) -> list[McpTool]: ...

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> McpCallResult: ...


def build_client(config: McpTransportConfig, *, timeout: float) -> McpClient:
    """按传输建客户端：**url 非空 ⇒ streamable-http，否则 stdio**。

    调用方只管把配置丢进来，不用自己判断传输。
    """
    HostedConnectorClient = _load_hosted().HostedConnectorClient
    hosted_kind_from_command = _load_hosted().hosted_kind_from_command

    hosted_kind = hosted_kind_from_command(str(config.command or ""))
    if hosted_kind:
        return HostedConnectorClient(kind=hosted_kind, credentials=dict(config.env or {}))
    url = str(config.url or "").strip()
    if url:
        return McpHttpClient(
            url=url,
            headers=dict(config.headers or {}),
            timeout=timeout,
        )
    return McpStdioClient(
        command=config.command,
        args=list(config.args or []),
        env=dict(config.env or {}),
        timeout=timeout,
    )
