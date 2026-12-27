"""Code Mode：用 Monty 沙箱执行模型写的 Python，宿主函数经 ToolGateway 调用工具。

安全边界：
* 沙箱没有文件系统、网络、环境变量和进程能力，只能调用显式传入的宿主函数；
* ``call_tool`` / 生成的工具函数只暴露本轮已授权、默认只读的工具；
* 每次嵌套调用仍由 ``run_tool`` 交给 ``ToolGateway``，schema / 策略 / 配额 / 审计都不绕过；
* 需要人工审批的调用暂停时保存 Monty 快照，审批通过后从快照继续，不重跑前面的代码。

见 docs/features/execution/code-mode.md。
"""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import hashlib
import hmac
import json
import keyword
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pydantic_monty
from pydantic_monty import (
    AsyncFunctionSnapshot,
    AsyncMonty,
    MontyComplete,
    MontyCrashedError,
    MontyError,
    MontyRuntimeError,
    MontyTypingError,
    ResourceLimits,
)
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.services.governance.policy import PolicyEngine
from app.services.tooling.core.output_schemas import output_schema_for
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.workspace import project_shell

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
ApprovalHandler = Callable[["CodeModePause"], Awaitable[None]]

_NO_VALUE = object()
MONTY_VERSION = str(getattr(pydantic_monty, "__version__", "unknown"))


@dataclass
class CodeModePause:
    """一个需要人工审批的嵌套调用；外层据此保存快照并暂停 run。"""

    tool_name: str
    arguments: dict[str, Any]
    call_id: str
    function_name: str
    snapshot: bytes
    stdout: str
    stderr: str
    calls: int
    output_used: int


@dataclass
class CodeModeResume:
    """从已保存的快照恢复 Code Mode 所需的信息。"""

    snapshot: bytes
    pending_function: str
    stdout: str = ""
    stderr: str = ""
    calls: int = 0
    output_used: int = 0
    snapshot_sha256: str = ""
    snapshot_hmac: str = ""
    monty_version: str = ""


class CodeModePaused(Exception):
    """on_approval 抛出：外层 run 需要暂停等待审批，而不是当作执行错误。"""

    def __init__(self, approval: Any) -> None:
        super().__init__("code mode paused for approval")
        self.approval = approval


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
                "需要人工审批的工具会在调用处暂停运行，审批通过后从暂停点继续。"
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


def _needs_approval(tool: Any, decision: Any) -> bool:
    return bool(
        tool.requires_approval
        or tool.approval_flow_id
        or decision.approval_flow_id
        or tool.name == "shell.exec"
        or tool.name in project_shell.EXEC
    )


def tool_requires_approval(db: Session, *, agent_id: str | None, tool_name: str) -> bool:
    """调用前再确认一次工具此刻是否仍需人工审批（策略可能在运行中变化）。"""
    try:
        tool = ToolRegistry(db).get_enabled(tool_name)
    except AppError:
        return False
    decision = PolicyEngine(db).evaluate_tool(agent_id=agent_id, tool=tool)
    if not decision.allowed:
        return False
    return _needs_approval(tool, decision)


def allowed_code_mode_tools(
    db: Session,
    *,
    agent_id: str | None,
    offered_tools: list[str],
    deferred_tools: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """本轮 Code Mode 可以暴露的工具（name / description / input_schema / approval_required）。

    默认只读；``CODE_MODE_ALLOW_WRITE`` 打开才放开写工具。
    需要人工审批的工具在 ``CODE_MODE_ALLOW_APPROVAL`` 打开时进入列表，调用时由外层挂起快照。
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
        if not settings.code_mode_allow_write and not tool.read_only:
            continue
        decision = engine.evaluate_tool(agent_id=agent_id, tool=tool)
        if not decision.allowed:
            continue
        approval_required = _needs_approval(tool, decision)
        if approval_required and not settings.code_mode_allow_approval:
            continue
        allowed.append(
            {
                "name": name,
                "description": tool.description or "",
                "input_schema": tool.input_schema or {},
                "output_schema": tool.output_schema or output_schema_for(name),
                "approval_required": approval_required,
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


def _camel(name: str) -> str:
    parts = re.split(r"[^0-9A-Za-z]+", name)
    return "".join(part[:1].upper() + part[1:] for part in parts if part) or "Value"


class _StubTypes:
    """把 JSON Schema 转成类型注解，并为嵌套对象生成 TypedDict。"""

    def __init__(self) -> None:
        self.defs: list[str] = []
        self._used: set[str] = set()
        self._cache: dict[int, str] = {}

    def _name(self, hint: str) -> str:
        base = f"_{_camel(hint)}"
        candidate = base
        index = 2
        while candidate in self._used:
            candidate = f"{base}{index}"
            index += 1
        self._used.add(candidate)
        return candidate

    def type_for(self, schema: Any, hint: str, stack: frozenset[int] = frozenset()) -> str:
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
                types = list(dict.fromkeys(self.type_for(item, hint, stack) for item in branches))
                return " | ".join(types) if types else "Any"
        kind = schema.get("type")
        if isinstance(kind, list):
            types = list(dict.fromkeys(self.type_for({**schema, "type": item}, hint, stack) for item in kind))
            return " | ".join(types) if types else "Any"
        if kind == "array":
            items = schema.get("items")
            if isinstance(items, dict):
                return f"list[{self.type_for(items, f'{hint}Item', stack)}]"
            return "list[Any]"
        if kind == "object":
            additional = schema.get("additionalProperties")
            properties = schema.get("properties")
            if isinstance(additional, dict) and not properties:
                value_type = self.type_for(additional, f"{hint}Value", stack)
                return f"dict[str, {value_type}]"
            return self._typed_dict(schema, hint, stack)
        primitive = {
            "string": "str",
            "integer": "int",
            "number": "float",
            "boolean": "bool",
            "null": "None",
        }
        if isinstance(kind, str):
            return primitive.get(kind, "Any")
        return "Any"

    def _typed_dict(self, schema: dict[str, Any], hint: str, stack: frozenset[int]) -> str:
        properties = schema.get("properties")
        if not isinstance(properties, dict) or not properties:
            return "dict[str, Any]"
        # 只在明确禁止额外字段时生成 TypedDict；否则额外键是合法的，dict[str, Any] 更准确。
        if schema.get("additionalProperties") is not False:
            return "dict[str, Any]"
        if any(
            not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name) for name in properties
        ):
            return "dict[str, Any]"
        schema_id = id(schema)
        if schema_id in stack:
            return "dict[str, Any]"
        cached = self._cache.get(schema_id)
        if cached is not None:
            return cached
        name = self._name(hint)
        required = set(schema.get("required") or [])
        child_stack = stack | {schema_id}
        fields: list[str] = []
        for prop_name, prop_schema in properties.items():
            annotation = self.type_for(prop_schema, f"{name}{_camel(prop_name)}", child_stack)
            if prop_name in required:
                fields.append(f"    {prop_name}: {annotation}")
            else:
                fields.append(f"    {prop_name}: NotRequired[{annotation}]")
        self.defs.append(f"class {name}(TypedDict):")
        self.defs.extend(fields)
        self._cache[schema_id] = name
        return name


def _type_check_stubs(allowed_tools: list[dict[str, Any]], functions: dict[str, str]) -> str:
    """为宿主函数生成类型存根，让 Monty 在运行前做一轮检查。"""
    types = _StubTypes()
    functions_lines = [
        "async def call_tool(name: str, arguments: dict[str, Any] | None = None, **kwargs: Any) -> Any: ...",
        "async def list_tools() -> list[dict[str, Any]]: ...",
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
                annotation = types.type_for(prop_schema, f"{functions[item['name']]}{_camel(prop_name)}")
                if prop_name in required:
                    params.append(f"{prop_name}: {annotation}")
                else:
                    params.append(f"{prop_name}: {annotation} = ...")
        signature = ", ".join(params) if valid else "**kwargs: Any"
        output_schema = item.get("output_schema")
        returns = (
            types.type_for(output_schema, f"{functions[item['name']]}Return")
            if isinstance(output_schema, dict) and output_schema
            else "Any"
        )
        functions_lines.append(f"async def {functions[item['name']]}({signature}) -> {returns}: ...")

    lines = ["from typing import Any, Literal, NotRequired, TypedDict", ""]
    if types.defs:
        lines.extend(types.defs)
        lines.append("")
    lines.extend(functions_lines)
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


def _approval_target(
    snapshot: Any,
    functions: dict[str, str],
    approval_tools: set[str],
) -> tuple[str, dict[str, Any]] | None:
    """若当前挂起点是一次需要审批的工具调用，返回 (工具名, 参数)。"""
    if not isinstance(snapshot, AsyncFunctionSnapshot):
        return None
    function_name = snapshot.function_name
    if not isinstance(function_name, str):
        return None
    if function_name == "call_tool":
        args = snapshot.args
        kwargs = snapshot.kwargs
        name: Any = args[0] if args else kwargs.get("name")
        arguments: dict[str, Any] = {}
        if len(args) > 1 and isinstance(args[1], dict):
            arguments.update(args[1])
        elif isinstance(kwargs.get("arguments"), dict):
            arguments.update(kwargs["arguments"])
        arguments.update({key: value for key, value in kwargs.items() if key not in {"name", "arguments"}})
        if isinstance(name, str) and name in approval_tools:
            return name, arguments
        return None
    for tool_name, wrapper_name in functions.items():
        if wrapper_name == function_name and tool_name in approval_tools:
            return tool_name, dict(snapshot.kwargs)
    return None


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


async def _execute(
    *,
    code: str | None,
    allowed_tools: list[dict[str, Any]],
    invoke: ToolInvoker,
    on_output: Callable[[str, str], None] | None,
    on_approval: ApprovalHandler | None,
    use_shared_pool: bool,
    timeout_seconds: float | None,
    resume: CodeModeResume | None = None,
    return_value: Any = _NO_VALUE,
    exception_message: str | None = None,
) -> dict[str, Any]:
    allowed = {item["name"] for item in allowed_tools}
    descriptions = {item["name"]: item.get("description", "") for item in allowed_tools}
    approval_by_name = {item["name"]: bool(item.get("approval_required")) for item in allowed_tools}
    functions = _function_names(allowed_tools)
    approval_tools = {name for name, required in approval_by_name.items() if required}
    stdout: list[str] = []
    stderr: list[str] = []
    output_budget = settings.code_mode_max_output_chars
    output_used = 0
    calls = 0
    if resume is not None:
        if resume.stdout:
            stdout.append(resume.stdout)
        if resume.stderr:
            stderr.append(resume.stderr)
        output_used = resume.output_used
        # 暂停时那次嵌套调用在恢复时执行/被拒绝，也算一次工具调用尝试。
        calls = resume.calls + 1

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

    async def list_tools() -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "function": functions.get(name, ""),
                "description": descriptions.get(name, ""),
                "approval_required": approval_by_name.get(name, False),
            }
            for name in allowed
        ]

    external_lookup: dict[str, Any] = {"call_tool": call_tool, "list_tools": list_tools}
    for item in allowed_tools:
        tool_name = item["name"]
        external_lookup[functions[tool_name]] = make_wrapper(tool_name)

    if resume is not None:
        target = resume.pending_function
        original = external_lookup.get(target)
        if original is None:
            raise RuntimeError("Code Mode 续跑失败：找不到待恢复的工具函数")
        consumed = {"done": False}

        async def preapproved(*args: Any, **kwargs: Any) -> Any:
            if not consumed["done"]:
                consumed["done"] = True
                if exception_message is not None:
                    raise RuntimeError(exception_message)
                if return_value is _NO_VALUE:
                    raise RuntimeError("Code Mode 续跑缺少工具结果")
                return _jsonable(return_value, max_chars=output_budget)
            return await original(*args, **kwargs)

        external_lookup[target] = preapproved

    error: str | None = None
    error_type: str | None = None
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
    type_check = bool(settings.code_mode_type_check) and resume is None
    stubs = _type_check_stubs(allowed_tools, functions) if type_check else None
    try:
        if resume is not None:
            if resume.monty_version and resume.monty_version != MONTY_VERSION:
                raise RuntimeError(
                    f"Code Mode 快照的 Monty 版本（{resume.monty_version}）"
                    f"与当前版本（{MONTY_VERSION}）不一致，无法恢复"
                )
            if resume.snapshot_sha256 and hashlib.sha256(resume.snapshot).hexdigest() != resume.snapshot_sha256:
                raise RuntimeError("Code Mode 快照校验失败，无法恢复")
            keys = [
                value
                for value in (
                    settings.code_mode_snapshot_hmac_key,
                    settings.code_mode_snapshot_hmac_key_previous,
                )
                if value
            ]
            if resume.snapshot_hmac:
                if not keys:
                    raise RuntimeError("Code Mode 快照带签名，但服务端未配置验签密钥")
                valid = any(
                    hmac.compare_digest(
                        hmac.new(key.encode("utf-8"), resume.snapshot, hashlib.sha256).hexdigest(),
                        resume.snapshot_hmac,
                    )
                    for key in keys
                )
                if not valid:
                    raise RuntimeError("Code Mode 快照签名校验失败，无法恢复")
            elif keys:
                raise RuntimeError("Code Mode 快照缺少签名，无法恢复")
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
            if resume is not None:
                snapshot = await session.load_snapshot(
                    resume.snapshot,
                    external_lookup=external_lookup,
                    print_callback=on_print,
                )
                if (
                    not isinstance(snapshot, AsyncFunctionSnapshot)
                    or snapshot.function_name != resume.pending_function
                ):
                    raise RuntimeError("Code Mode 续跑失败：快照与待审批调用不匹配")
                # 先消费掉被审批的那次调用（override 一次性返回结果或抛异常）。
                snapshot = await snapshot.resume_auto()
            else:
                if code is None:
                    raise RuntimeError("Code Mode 缺少代码")
                snapshot = await session.feed_start(
                    code,
                    external_lookup=external_lookup,
                    print_callback=on_print,
                )
            while not isinstance(snapshot, MontyComplete):
                approval_target = _approval_target(snapshot, functions, approval_tools)
                if approval_target is not None:
                    if on_approval is None:
                        raise RuntimeError("Code Mode 需要人工审批，但没有配置审批处理器")
                    tool_name, arguments = approval_target
                    await on_approval(
                        CodeModePause(
                            tool_name=tool_name,
                            arguments=arguments,
                            call_id=f"code-{uuid4().hex}",
                            function_name=str(getattr(snapshot, "function_name", "")),
                            snapshot=snapshot.dump(),
                            stdout="".join(stdout),
                            stderr="".join(stderr),
                            calls=calls,
                            output_used=output_used,
                        )
                    )
                snapshot = await snapshot.resume_auto()
            value = snapshot.output
    except CodeModePaused:
        raise
    except MontyError as exc:
        error = _error_text(exc)
        if isinstance(exc, MontyTypingError):
            error_type = "type_check"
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
        "error_type": error_type,
        "tool_calls": calls,
    }


async def run_code_mode(
    *,
    code: str,
    allowed_tools: list[dict[str, Any]],
    invoke: ToolInvoker,
    on_output: Callable[[str, str], None] | None = None,
    on_approval: ApprovalHandler | None = None,
    use_shared_pool: bool = True,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """执行一段 Code Mode 代码。"""
    return await _execute(
        code=code,
        allowed_tools=allowed_tools,
        invoke=invoke,
        on_output=on_output,
        on_approval=on_approval,
        use_shared_pool=use_shared_pool,
        timeout_seconds=timeout_seconds,
    )


async def resume_code_mode(
    *,
    resume: CodeModeResume,
    allowed_tools: list[dict[str, Any]],
    invoke: ToolInvoker,
    on_output: Callable[[str, str], None] | None = None,
    on_approval: ApprovalHandler | None = None,
    use_shared_pool: bool = True,
    timeout_seconds: float | None = None,
    return_value: Any = _NO_VALUE,
    exception_message: str | None = None,
) -> dict[str, Any]:
    """从审批暂停点恢复执行；``return_value`` 或 ``exception_message`` 二选一。"""
    return await _execute(
        code=None,
        allowed_tools=allowed_tools,
        invoke=invoke,
        on_output=on_output,
        on_approval=on_approval,
        use_shared_pool=use_shared_pool,
        timeout_seconds=timeout_seconds,
        resume=resume,
        return_value=return_value,
        exception_message=exception_message,
    )
