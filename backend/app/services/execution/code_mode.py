"""Code Mode：用 Monty 沙箱执行模型写的 Python，宿主函数经 ToolGateway 调用工具。

安全边界：
* 沙箱没有文件系统、网络、环境变量和进程能力，只能调用显式传入的宿主函数；
* ``call_tool`` / 生成的工具函数只暴露本轮已授权、默认只读、无需审批的工具；
* 每次嵌套调用仍由 ``run_tool`` 交给 ``ToolGateway``，schema / 策略 / 配额 / 审计都不绕过。

见 docs/features/execution/code-mode.md。
"""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import json
import keyword
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic_monty import (
    AsyncMonty,
    MontyCrashedError,
    MontyError,
    MontyRuntimeError,
    MontyTypingError,
    ResourceLimits,
)
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.governance.policy import PolicyEngine
from app.services.tooling.core.registry import ToolRegistry

logger = logging.getLogger(__name__)

CODE_MODE_TOOL_NAME = "code_mode.run"

#: 内部控制/交互工具，放进代码里只会让流程更难审计。
_DENIED_TOOLS = frozenset(
    {
        CODE_MODE_TOOL_NAME,
        "ask_user",
        "spawn_subagent",
        "spawn_subagents",
    }
)

ToolInvoker = Callable[[str, dict[str, Any]], Awaitable[Any]]

# Code Mode 共用一个进程级 worker 池；池绑定到创建它的事件循环。
# 只在生命周期内单循环的 Web 进程里复用，避免每次调用都重新拉起 worker。
_pool: AsyncMonty | None = None
_pool_loop: asyncio.AbstractEventLoop | None = None
_pool_signature: tuple[float, int] | None = None
_pool_lock: asyncio.Lock | None = None
_pool_lock_loop: asyncio.AbstractEventLoop | None = None


def code_mode_spec() -> dict[str, Any]:
    """``code_mode.run`` 的工具 schema。"""
    return {
        "type": "function",
        "function": {
            "name": CODE_MODE_TOOL_NAME,
            "description": (
                "在轻量 Python 沙箱（Monty）里执行一段代码，编排当前会话已提供的工具。"
                "工具会以 Python 函数暴露（函数名用 list_tools() 查看），"
                "也可以用 call_tool(name, arguments) 调用。适合把多步工具调用合并成一次执行。"
                "沙箱没有文件系统/网络，只能通过提供的工具函数访问外部，"
                "也不支持第三方包（标准库为子集）。"
                "print 会实时输出并随结果返回；最后一个表达式的值作为 result 返回。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "要执行的 Python 代码。可直接调用 list_tools() 列出的工具函数。",
                    }
                },
                "required": ["code"],
                "additionalProperties": False,
            },
        },
    }


def allowed_code_mode_tools(
    db: Session,
    *,
    agent_id: str | None,
    offered_tools: list[str],
    deferred_tools: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """本轮 Code Mode 可以暴露的工具（name + description + input_schema）。

    筛选条件见文档 §3。默认只读；``CODE_MODE_ALLOW_WRITE`` 打开才放开写工具。
    需要人工审批（工具标记或策略审批流）的工具不进入 Code Mode。
    """
    enabled = {tool.name: tool for tool in ToolRegistry(db).list_enabled()}
    engine = PolicyEngine(db)
    deferred = set(deferred_tools)
    allowed: list[dict[str, Any]] = []
    for name in offered_tools:
        if name in deferred or name in _DENIED_TOOLS:
            continue
        tool = enabled.get(name)
        if tool is None:
            continue
        if tool.requires_approval or tool.approval_flow_id:
            continue
        if not settings.code_mode_allow_write and not tool.read_only:
            continue
        decision = engine.evaluate_tool(agent_id=agent_id, tool=tool)
        if not decision.allowed or decision.approval_flow_id:
            continue
        allowed.append(
            {
                "name": name,
                "description": tool.description or "",
                "input_schema": tool.input_schema or {},
            }
        )
    return allowed


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _jsonable(value: Any, *, max_chars: int, depth: int = 0) -> Any:
    """把 Monty 返回值收口成可 JSON 序列化的形状，并限制体积。"""
    if depth > 8:
        return _clip(str(value), max_chars)
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return _clip(value, max_chars)
    if isinstance(value, bytes | bytearray):
        return _clip(bytes(value).decode("utf-8", "replace"), max_chars)
    if isinstance(value, dict):
        return {
            str(key): _jsonable(item, max_chars=max_chars, depth=depth + 1)
            for key, item in list(value.items())[:200]
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [_jsonable(item, max_chars=max_chars, depth=depth + 1) for item in list(value)[:200]]
    return _clip(repr(value), max_chars)


def _error_text(exc: MontyError) -> str:
    if isinstance(exc, MontyTypingError):
        return exc.display()
    if isinstance(exc, MontyRuntimeError):
        return exc.display(format="type-msg")
    if isinstance(exc, MontyCrashedError):
        return f"沙箱异常中止：{exc}"
    return str(exc)


def _literal(values: list[Any]) -> str:
    if not all(isinstance(value, str | int | float | bool | type(None)) for value in values):
        return "Any"
    return f"Literal[{', '.join(repr(value) for value in values)}]"


def _stub_type(schema: Any) -> str:
    """把 JSON Schema 映射成最保守的 Python 类型注解。"""
    if not isinstance(schema, dict):
        return "Any"
    if "const" in schema:
        return _literal([schema["const"]])
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return _literal(enum)
    for key in ("anyOf", "oneOf"):
        branches = schema.get(key)
        if isinstance(branches, list) and branches:
            types = list(dict.fromkeys(_stub_type(item) for item in branches))
            return " | ".join(types) if types else "Any"
    kind = schema.get("type")
    if isinstance(kind, list):
        types = list(dict.fromkeys(_stub_type({**schema, "type": item}) for item in kind))
        return " | ".join(types) if types else "Any"
    if kind == "array":
        items = schema.get("items")
        return f"list[{_stub_type(items)}]" if isinstance(items, dict) else "list[Any]"
    primitive = {
        "string": "str",
        "integer": "int",
        "number": "float",
        "boolean": "bool",
        "array": "list[Any]",
        "object": "dict[str, Any]",
        "null": "None",
    }
    if isinstance(kind, str):
        return primitive.get(kind, "Any")
    return "Any"


def _type_check_stubs(allowed_tools: list[dict[str, Any]], functions: dict[str, str]) -> str:
    """为宿主函数生成类型存根，让 Monty 在运行前做一轮检查。"""
    lines = [
        "from typing import Any, Literal",
        "",
        "async def call_tool(name: str, arguments: dict[str, Any] | None = None, **kwargs: Any) -> Any: ...",
        "async def list_tools() -> list[dict[str, str]]: ...",
    ]
    for item in allowed_tools:
        schema = item.get("input_schema")
        properties = schema.get("properties") if isinstance(schema, dict) else None
        required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
        params: list[str] = []
        valid = isinstance(properties, dict)
        if isinstance(properties, dict):
            for prop_name, prop_schema in properties.items():
                if not isinstance(prop_name, str) or not prop_name.isidentifier() or keyword.iskeyword(prop_name):
                    valid = False
                    break
                annotation = _stub_type(prop_schema)
                if prop_name in required:
                    params.append(f"{prop_name}: {annotation}")
                else:
                    params.append(f"{prop_name}: {annotation} = ...")
        signature = ", ".join(params) if valid else "**kwargs: Any"
        lines.append(f"async def {functions[item['name']]}({signature}) -> Any: ...")
    return "\n".join(lines)


def _function_names(allowed_tools: list[dict[str, Any]]) -> dict[str, str]:
    """把工具名映射成合法的 Python 函数名（避免关键字/内置/重复）。"""
    used = {"call_tool", "list_tools"}
    names: dict[str, str] = {}
    for item in allowed_tools:
        tool_name = item["name"]
        candidate = re.sub(r"\W+", "_", tool_name).strip("_") or "tool"
        if candidate[0].isdigit():
            candidate = f"tool_{candidate}"
        if keyword.iskeyword(candidate) or hasattr(builtins, candidate) or candidate in used:
            candidate = f"tool_{candidate}"
        base = candidate
        index = 2
        while candidate in used:
            candidate = f"{base}_{index}"
            index += 1
        used.add(candidate)
        names[tool_name] = candidate
    return names


async def _close_pool() -> None:
    global _pool, _pool_loop, _pool_signature
    pool = _pool
    _pool = None
    _pool_loop = None
    _pool_signature = None
    if pool is not None:
        with contextlib.suppress(Exception):
            await pool.__aexit__(None, None, None)


async def shutdown_code_mode_pool() -> None:
    """进程停机 / 测试收尾时关闭共享 worker 池。"""
    await _close_pool()


async def _shared_pool() -> AsyncMonty:
    global _pool, _pool_loop, _pool_signature, _pool_lock, _pool_lock_loop
    loop = asyncio.get_running_loop()
    if _pool_lock is None or _pool_lock_loop is not loop:
        _pool_lock = asyncio.Lock()
        _pool_lock_loop = loop
    async with _pool_lock:
        signature = (float(settings.code_mode_timeout_seconds), int(settings.code_mode_max_workers))
        if _pool is not None and _pool_loop is loop and _pool_signature == signature:
            return _pool
        # 事件循环换了（通常只在测试里发生）：旧池的 worker 已无法在本循环回收。
        if _pool is not None:
            await _close_pool()
        pool = AsyncMonty(
            min_processes=1,
            max_processes=max(1, int(settings.code_mode_max_workers)),
            max_checkouts_per_worker=1000,
            checkout_timeout=max(30.0, float(settings.code_mode_timeout_seconds) * 3),
            request_timeout=float(settings.code_mode_timeout_seconds) + 60.0,
        )
        await pool.__aenter__()
        _pool = pool
        _pool_loop = loop
        _pool_signature = signature
        return pool


async def run_code_mode(
    *,
    code: str,
    allowed_tools: list[dict[str, Any]],
    invoke: ToolInvoker,
    on_output: Callable[[str, str], None] | None = None,
    use_shared_pool: bool = True,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """执行一段 Code Mode 代码。

    ``invoke`` 由调用方提供（通常是 ``run_tool`` 的嵌套调用闭包），
    负责真正走 ToolGateway 并返回工具结果。``on_output`` 收到沙箱的实时 print 输出。
    """
    allowed = {item["name"] for item in allowed_tools}
    descriptions = {item["name"]: item.get("description", "") for item in allowed_tools}
    functions = _function_names(allowed_tools)
    stdout: list[str] = []
    stderr: list[str] = []
    output_budget = settings.code_mode_max_output_chars
    output_used = 0
    calls = 0

    def on_print(stream: str, text: str) -> None:
        nonlocal output_used
        remaining = output_budget - output_used
        if remaining <= 0:
            return
        piece = text[:remaining]
        output_used += len(piece)
        (stdout if stream == "stdout" else stderr).append(piece)
        if on_output is not None:
            on_output(stream, piece)

    async def call_tool(name: str, arguments: dict[str, Any] | None = None, **kwargs: Any) -> Any:
        nonlocal calls
        if not isinstance(name, str) or name not in allowed:
            raise RuntimeError(f"工具不可用或未在本轮 Code Mode 暴露：{name!r}")
        if arguments is None:
            payload: dict[str, Any] = {}
        elif isinstance(arguments, dict):
            payload = dict(arguments)
        else:
            raise RuntimeError("call_tool 的 arguments 必须是对象")
        payload.update(kwargs)
        calls += 1
        if calls > settings.code_mode_max_calls:
            raise RuntimeError(f"单次 Code Mode 最多调用 {settings.code_mode_max_calls} 次工具")
        return _jsonable(await invoke(name, payload), max_chars=output_budget)

    def make_wrapper(tool_name: str) -> Callable[..., Awaitable[Any]]:
        async def wrapper(**kwargs: Any) -> Any:
            return await call_tool(tool_name, kwargs)

        wrapper.__name__ = functions[tool_name]
        wrapper.__doc__ = descriptions.get(tool_name, "")
        return wrapper

    async def list_tools() -> list[dict[str, str]]:
        return [
            {
                "name": name,
                "function": functions.get(name, ""),
                "description": descriptions.get(name, ""),
            }
            for name in allowed
        ]

    external_lookup: dict[str, Any] = {"call_tool": call_tool, "list_tools": list_tools}
    for item in allowed_tools:
        tool_name = item["name"]
        external_lookup[functions[tool_name]] = make_wrapper(tool_name)

    error: str | None = None
    value: Any = None
    feed_timeout = (
        float(timeout_seconds)
        if timeout_seconds is not None and timeout_seconds > 0
        else float(settings.code_mode_timeout_seconds)
    )
    limits = ResourceLimits(
        max_memory=int(settings.code_mode_memory_mb) * 1024 * 1024,
        max_feed_duration_secs=feed_timeout,
        max_recursion_depth=int(settings.code_mode_max_recursion_depth),
        max_suspensions=int(settings.code_mode_max_calls) * 4 + 8,
    )
    request_timeout = feed_timeout + 60.0
    type_check = bool(settings.code_mode_type_check)
    stubs = _type_check_stubs(allowed_tools, functions) if type_check else None
    try:
        async with contextlib.AsyncExitStack() as stack:
            if use_shared_pool:
                pool = await _shared_pool()
            else:
                pool = await stack.enter_async_context(
                    AsyncMonty(
                        max_processes=1,
                        max_checkouts_per_worker=1,
                        request_timeout=request_timeout,
                    )
                )
            session = await stack.enter_async_context(
                pool.checkout(limits=limits, type_check=type_check, type_check_stubs=stubs)
            )
            value = await session.feed_run(
                code,
                external_lookup=external_lookup,
                print_callback=on_print,
            )
    except MontyError as exc:
        error = _error_text(exc)
    except Exception as exc:  # 宿主/worker 启动失败等，不该把整个 run 打挂
        logger.exception("code mode failed unexpectedly")
        error = f"Code Mode 执行失败：{exc}"

    result = _jsonable(value, max_chars=output_budget)
    if error is None:
        try:
            serialized = json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError):
            serialized = ""
        if len(serialized) > output_budget:
            result = {"truncated": True, "preview": serialized[:output_budget]}
    return {
        "ok": error is None,
        "stdout": "".join(stdout),
        "stderr": "".join(stderr),
        "result": result,
        "error": error,
        "tool_calls": calls,
    }
