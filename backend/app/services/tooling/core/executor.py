"""工具执行。

关键安全性质：**注册一个 ToolDefinition 不会产生任何执行能力**。
只有下面三条路径之一能真正执行，其余一律显式失败，绝不「悄悄降级」：

1. `builtin` —— 名字命中内建白名单（echo、current_time，以及浏览器那三个异步实现）；
2. `mcp` —— 转发给**运维声明或平台超管装好**的 MCP 服务器（环境变量
   `MCP_SERVERS` 或受管目录），数据库里只保存服务器名，不能携带命令行；
3. `executor` —— 交给 Rust Executor，在 Docker 容器里执行（V0.3）；
4. `plugin` —— 本地插件目录里的插件，**由运维放置**，数据库里只保存插件名。

MCP 是「借壳执行」的高风险点：拥有 write:tools 的管理员只能引用已声明的服务器，
无法通过注册工具来跑任意二进制。executor 同理：镜像与运行时由工具定义约束，
命令只能来自模型参数，并且完整经过 schema 校验、策略与审计。plugin 遵循同一条线：
插件目录不在 API 的可写范围内，``config`` 里只有插件名。
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.telemetry import span
from app.models.entities import Agent, ToolDefinition
from app.services.artifacts.service import (
    ArtifactStore,
    collect_from_workspace,
    resolve_input_mounts,
)
from app.services.browser.tools import BROWSER_TOOL_NAMES, browser_enabled, run_browser_tool
from app.services.execution import code_mode
from app.services.execution.executor_client import ExecutorClient, ExecutorLogLine, ExecutorRun
from app.services.execution.executor_policy import validate_image
from app.services.governance.data_egress import check_destination
from app.services.integrations.mcp_client import McpError
from app.services.integrations.mcp_pool import get_mcp_pool
from app.services.integrations.mcp_servers import TRANSPORT_HTTP, known_server_names, resolve_mcp_server
from app.services.integrations.plugins import find_plugin, run_plugin
from app.services.plugins.discovery import find_package
from app.services.plugins.runtime import supervisor as plugin_supervisor
from app.services.tooling.builtin import scoped
from app.services.tooling.builtin.ask_user import ASK_USER_TOOL, run_ask_user
from app.services.tooling.builtin.backend_status import backend_status
from app.services.tooling.builtin.current_time import run_current_time
from app.services.tooling.builtin.installed_software import (
    INSTALLED_SOFTWARE_TOOL,
    run_installed_software,
)
from app.services.tooling.isolated_plugin import run_isolated_plugin
from app.services.tooling.preview.bundle import bundle
from app.services.tooling.preview.checks import inspect_preview, save_evidence
from app.services.tooling.preview.styles import check_responsive, trace_style
from app.services.tooling.preview.validation import (
    check_accessibility,
    compare_interaction,
    compare_layout,
    verify_links,
)
from app.services.tooling.text_plugins import run_text_plugin, supports_text_plugin
from app.services.tooling.workspace import actions as workspace_actions
from app.services.tooling.workspace import code_navigation, desktop_shell, shell
from app.services.tooling.workspace.directory_tree import (
    GLOB_TOOL_NAME,
    GREP_TOOL_NAME,
    LIST_TOOL_NAME,
    TREE_TOOL_NAMES,
    glob_local_directory,
    grep_local_directory,
    list_local_directory,
)
from app.services.tooling.workspace.local_directory import (
    CHECK_LINKS_TOOL_NAME,
    DOCUMENT_TOOL_NAME,
    EXPORT_ZIP_TOOL_NAME,
    LOCAL_DIRECTORY_TOOLS,
    MKDIR_TOOL_NAME,
    MOVE_TOOL_NAME,
    STAT_TOOL_NAME,
    check_workspace_links,
    create_local_file,
    export_workspace_zip,
    make_local_directory,
    modify_local_file,
    move_local_file,
    read_local_document,
    read_local_file,
    stat_local_file,
)
from app.services.tooling.workspace.local_directory import CREATE_TOOL_NAME as LOCAL_CREATE_TOOL
from app.services.tooling.workspace.local_directory import TOOL_NAME as LOCAL_READ_TOOL
from app.services.tooling.workspace.local_directory import WRITE_TOOL_NAME as LOCAL_WRITE_TOOL

logger = logging.getLogger(__name__)

#: 内置实现的统一签名：**第一个参数是工具参数，其余是调度器按工具类型追加的关键字参数**
#: （例如本地目录工具要 `grant_key`）。所以这里只能是 `Callable[..., ...]`——
#: 把签名写成 `Callable[[dict], dict]` 会谎称「所有实现都只吃一个参数」，
#: 而调度器在 `LOCAL_DIRECTORY_TOOLS` 分支里确实会多传一个 `grant_key`。
BuiltinImplementation = Callable[..., dict[str, Any]]


def _echo(arguments: dict[str, Any]) -> dict[str, Any]:
    return {"text": arguments.get("text", "")}


def _current_time(arguments: dict[str, Any]) -> dict[str, Any]:
    # 移植自 octop-harness：带时区与中英文星期。模型自己算星期是稳定出错的一类，
    # 所以这里把结论直接算好（实现见 `services/tooling/builtin/current_time.py`）。
    return run_current_time(arguments)


# 内建实现的唯一白名单。名字不在这里，就无法执行。
BUILTIN_IMPLEMENTATIONS: dict[str, BuiltinImplementation] = {
    **code_navigation.IMPLEMENTATIONS,
    "desktop.backend_status": backend_status,
    INSTALLED_SOFTWARE_TOOL: run_installed_software,
    LOCAL_READ_TOOL: read_local_file,
    LOCAL_WRITE_TOOL: modify_local_file,
    LOCAL_CREATE_TOOL: create_local_file,
    MKDIR_TOOL_NAME: make_local_directory,
    MOVE_TOOL_NAME: move_local_file,
    STAT_TOOL_NAME: stat_local_file,
    DOCUMENT_TOOL_NAME: read_local_document,
    CHECK_LINKS_TOOL_NAME: check_workspace_links,
    EXPORT_ZIP_TOOL_NAME: export_workspace_zip,
    # 只读树工具：列目录 / 按模式找文件 / 全文检索（移植自 deepagents）。
    LIST_TOOL_NAME: list_local_directory,
    GLOB_TOOL_NAME: glob_local_directory,
    GREP_TOOL_NAME: grep_local_directory,
    # 提问工具的兜底实现：正常路径由 /approvals/{id}/answer 回灌答案，
    # 这里只在「被通用审批端点批准」或 headless 时被执行。
    ASK_USER_TOOL: run_ask_user,
    "echo": _echo,
    "current_time": _current_time,
}


AsyncBuiltinImplementation = Callable[..., Awaitable[dict[str, Any]]]

# 异步内建实现的唯一白名单。统一签名：
#
#     async def impl(tool_name, arguments, *, artifact_store, invocation_id, run_id, agent_id)
#
# 为什么不复用上面那份：同步实现会被 `asyncio.to_thread` 丢进线程池，而浏览器
# 必须留在当前事件循环里——CDP 的 WebSocket 连接绑定在创建它的循环上，
# 换一个循环复用会直接报 `attached to a different loop`。
BUILTIN_ASYNC_IMPLEMENTATIONS: dict[str, AsyncBuiltinImplementation] = dict.fromkeys(
    BROWSER_TOOL_NAMES, run_browser_tool
)


async def execute_tool(
    tool: ToolDefinition,
    arguments: dict[str, Any],
    *,
    invocation_id: str | None = None,
    run_id: str | None = None,
    artifact_store: ArtifactStore | None = None,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
    directory_grant_key: str | None = None,
    directory_restricted: bool = False,
    tool_config: dict[str, Any] | None = None,
    agent_id: str | None = None,
    mcp_server: Any | None = None,
) -> dict[str, Any]:
    """执行一次工具调用。

    ``tool_config`` 是**每 Agent 配置**（只有插件用得到，见 `plugin_config.py`），
    由调用方（工具网关）从数据库读好传进来——执行层不碰会话，也不碰租户。
    ``mcp_server`` 同理：连接器的服务器配置（地址 + 请求头）由网关解析好后传进来。
    """
    if tool.execution_type == "builtin":
        return await _execute_builtin(
            tool,
            arguments,
            directory_grant_key=directory_grant_key,
            artifact_store=artifact_store,
            invocation_id=invocation_id,
            run_id=run_id,
            agent_id=agent_id,
        )
    if tool.execution_type == "mcp":
        return await _execute_mcp(tool, arguments, server_override=mcp_server)
    if tool.execution_type == "executor":
        if tool.name == "shell.exec" and agent_id and artifact_store is not None:
            db = artifact_store.db
            if tool_config or shell.shell_config(db, agent_id).get("mode") in desktop_shell.MODES:
                timeout = min(
                    tool.timeout_seconds or settings.executor_timeout_seconds, settings.executor_timeout_seconds
                )
                return await desktop_shell.execute(db, agent_id, arguments["command"], tool_config, timeout)
        return await _execute_executor(
            tool,
            arguments,
            invocation_id=invocation_id,
            run_id=run_id,
            artifact_store=artifact_store,
            on_log=on_log,
            directory_restricted=directory_restricted,
            agent_id=agent_id,
        )
    if tool.execution_type == "plugin":
        return await _execute_plugin(
            tool,
            arguments,
            directory_restricted=directory_restricted,
            tool_config=tool_config,
            agent_id=agent_id,
        )

    raise AppError(
        ErrorCode.EXECUTOR_NOT_AVAILABLE,
        f"execution_type={tool.execution_type} 没有可用的执行后端",
        status_code=501,
    )


async def _execute_builtin(
    tool: ToolDefinition,
    arguments: dict[str, Any],
    *,
    directory_grant_key: str | None,
    artifact_store: ArtifactStore | None = None,
    invocation_id: str | None = None,
    run_id: str | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    # 异步实现先查：它要的是当前事件循环，不能进线程池。
    if tool.name in scoped.TOOLS:
        return await scoped.execute(agent_id, tool.name, arguments)
    if tool.name == workspace_actions.COMPARE:
        if not artifact_store or not invocation_id or not run_id:
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "截图比较需要运行产物上下文", status_code=422)
        return workspace_actions.compare(arguments, artifact_store, invocation_id, run_id)
    if tool.name in workspace_actions.DIRECTORY_ACTIONS:
        if not directory_grant_key or not agent_id:
            raise AppError(ErrorCode.POLICY_DENIED, "缺少项目目录授权", status_code=403)
        if tool.name == workspace_actions.BUNDLE:
            return await asyncio.to_thread(bundle, arguments["entry"], directory_grant_key)
        if tool.name in {
            workspace_actions.DIAGNOSE,
            workspace_actions.SMOKE,
            workspace_actions.TRACE,
            workspace_actions.RESPONSIVE,
            workspace_actions.LAYOUT,
            workspace_actions.LINKS,
            workspace_actions.INTERACTION,
            workspace_actions.A11Y,
        }:
            if not browser_enabled():
                raise AppError(ErrorCode.POLICY_DENIED, "浏览器工具未启用", status_code=403)
            status = await asyncio.to_thread(
                workspace_actions.preview, workspace_actions.STATUS, {}, agent_id, directory_grant_key
            )
            if not status.get("ready"):
                raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "请先启动可访问的项目预览", status_code=422)
            if tool.name not in {workspace_actions.DIAGNOSE, workspace_actions.SMOKE}:
                inspection = {
                    workspace_actions.TRACE: trace_style,
                    workspace_actions.RESPONSIVE: check_responsive,
                    workspace_actions.LAYOUT: compare_layout,
                    workspace_actions.LINKS: verify_links,
                    workspace_actions.INTERACTION: compare_interaction,
                    workspace_actions.A11Y: check_accessibility,
                }[tool.name]
                inspection_args = (
                    {"entry_url": status["url"]} if tool.name == workspace_actions.LINKS else arguments
                )
                report, images = await asyncio.to_thread(
                    inspect_preview, status["url"], inspection=inspection, arguments=inspection_args
                )
                if artifact_store and invocation_id and run_id:
                    for view, image in zip(report.get("viewports", []), images, strict=True):
                        view["screenshot_artifact_id"] = save_evidence(
                            image,
                            artifact_store,
                            invocation_id,
                            run_id,
                            tool=tool.name,
                            filename=f"viewport-{view['width']}.png",
                        )
                return report
            report, image = await asyncio.to_thread(inspect_preview, status["url"], arguments.get("steps"))
            if image and artifact_store and invocation_id and run_id:
                report["screenshot_artifact_id"] = save_evidence(image, artifact_store, invocation_id, run_id)
            return report
        if tool.name == workspace_actions.RUN:
            return await workspace_actions.run_script(arguments, directory_grant_key)
        if tool.name == workspace_actions.READ:
            return await asyncio.to_thread(workspace_actions.read_many, arguments, directory_grant_key)
        return await asyncio.to_thread(
            workspace_actions.preview, tool.name, arguments, agent_id, directory_grant_key
        )
    async_impl = BUILTIN_ASYNC_IMPLEMENTATIONS.get(tool.name)
    if async_impl is not None:
        try:
            return await asyncio.wait_for(
                async_impl(
                    tool.name,
                    arguments,
                    artifact_store=artifact_store,
                    invocation_id=invocation_id,
                    run_id=run_id,
                    agent_id=agent_id,
                ),
                timeout=tool.timeout_seconds,
            )
        except TimeoutError as exc:
            raise AppError(
                ErrorCode.TOOL_TIMEOUT,
                f"工具执行超时（{tool.timeout_seconds}s）",
                status_code=504,
            ) from exc

    implementation = BUILTIN_IMPLEMENTATIONS.get(tool.name)
    if implementation is None:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"工具 {tool.name} 没有可用的内置实现",
            status_code=500,
        )

    try:
        # 内建实现是同步的，放线程池跑以适配超时控制。
        kwargs: dict[str, Any] = {}
        if tool.name in LOCAL_DIRECTORY_TOOLS or tool.name in TREE_TOOL_NAMES:
            if directory_grant_key is None:
                raise AppError(ErrorCode.POLICY_DENIED, "本地目录授权无效", status_code=403)
            kwargs["grant_key"] = directory_grant_key
        return await asyncio.wait_for(
            asyncio.to_thread(implementation, arguments, **kwargs),
            timeout=tool.timeout_seconds,
        )
    except TimeoutError as exc:
        raise AppError(
            ErrorCode.TOOL_TIMEOUT,
            f"工具执行超时（{tool.timeout_seconds}s）",
            status_code=504,
        ) from exc
    except AppError:
        raise
    except Exception as exc:  # 防御性兜底：实现内部的异常不向外泄露细节
        logger.exception("tool execution crashed", extra={"fields": {"tool": tool.name}})
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "工具执行失败", status_code=500) from exc


async def _execute_plugin(
    tool: ToolDefinition,
    arguments: dict[str, Any],
    *,
    directory_restricted: bool = False,
    tool_config: dict[str, Any] | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """执行本地插件目录里的插件。

    插件的**位置与命令行属于运维配置**：数据库里只有 `config.plugin`（插件名），
    执行时按名字去插件目录里找。和 MCP 的 `config.server` 必须存在于
    `settings.mcp_servers` 是同一条规则——注册工具不等于获得执行能力。
    """
    config = tool.config or {}
    plugin_name = str(config.get("plugin") or "").strip()
    if not plugin_name:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"工具 {tool.name} 是插件类型，但缺少 config.plugin",
            status_code=500,
        )

    # v3 插件按包 + 组件寻址；v2 没有 component，继续走原来的按次子进程路径。
    component_name = str(config.get("component") or "").strip()
    if component_name:
        if directory_restricted:
            raise AppError(
                ErrorCode.POLICY_DENIED,
                "v3 插件需要长驻进程与 SDK，暂不支持在隔离执行器中运行",
                status_code=403,
            )
        package = find_package(plugin_name)
        if package is None:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"插件 {plugin_name} 不在插件目录里（插件只能由运维放置）",
                status_code=500,
            )
        if package.legacy:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"插件 {plugin_name} 是 v2 插件，不接受 component 配置",
                status_code=500,
            )
        component = next((item for item in package.tools if item.id == component_name), None)
        if component is None:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"插件 {plugin_name} 没有工具组件 {component_name}",
                status_code=500,
            )
        timeout = float(tool.timeout_seconds or component.timeout_seconds or package.runtime.timeout_seconds)
        if component.timeout_seconds is not None:
            timeout = min(timeout, component.timeout_seconds)
        with span("plugin.run", **{"plugin.name": plugin_name}) as current:
            result = await plugin_supervisor().invoke_tool(
                package,
                component,
                arguments,
                config=tool_config,
                context={
                    "agent_id": agent_id,
                    "tenant_id": getattr(tool, "tenant_id", None),
                    "tool_name": tool.name,
                },
                timeout=timeout,
            )
            current.set_attribute("plugin.name", plugin_name)
        return result

    spec = find_plugin(plugin_name)
    if spec is None:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"插件 {plugin_name} 不在插件目录里（插件只能由运维放置）",
            status_code=500,
        )
    if spec.kind != "tool":
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"插件 {plugin_name} 的 kind 是 {spec.kind}，不能当作工具执行",
            status_code=500,
        )

    timeout = min(float(tool.timeout_seconds or spec.timeout_seconds), spec.timeout_seconds)

    with span("plugin.run", **{"plugin.name": plugin_name}) as current:
        if directory_restricted and tool.name == spec.name and supports_text_plugin(spec):
            result = run_text_plugin(spec.name, arguments, tool_config)
        elif directory_restricted:
            # 隔离执行器只认「单文件 Python 插件」，也不传配置——
            # 那一层是禁网沙箱，配置要进沙箱还得先定义文件分发规则，
            # 在没定义清楚之前，宁可让配置显式不生效也不要半生效。
            result = await run_isolated_plugin(spec, arguments, timeout=timeout)
        else:
            result = await run_plugin(
                spec,
                arguments,
                timeout=timeout,
                config=tool_config,
                agent_id=agent_id,
            )
        current.set_attribute("plugin.name", plugin_name)
    return result


async def _execute_mcp(
    tool: ToolDefinition,
    arguments: dict[str, Any],
    *,
    server_override: Any | None = None,
) -> dict[str, Any]:
    config = tool.config or {}
    server_name = str(config.get("server") or "")
    remote_tool = str(config.get("tool") or tool.name)

    if not server_name:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"工具 {tool.name} 是 MCP 类型，但缺少 config.server",
            status_code=500,
        )

    # 连接器（conn:{id}:{kind}）的配置由调用方解析好传进来：它的服务器地址与
    # 凭证来自数据库，执行层拿不到会话，也不该去碰租户（分层约束）。
    server = server_override if server_override is not None else resolve_mcp_server(server_name)
    if server is None:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"MCP 服务器 {server_name} 未在配置中声明"
            "（只能由运维通过 MCP_SERVERS 声明，或由平台超管从 MCP 市场安装）",
            status_code=500,
        )

    destination = f"{server_name}:{server.url}" if server.transport == TRANSPORT_HTTP else server_name
    check_destination("mcp", destination)
    timeout = min(tool.timeout_seconds or settings.mcp_timeout_seconds, settings.mcp_timeout_seconds)
    if server.transport == TRANSPORT_HTTP:
        # streamable-http 的单请求另有一道上限：比整体预算更紧时以它为准。
        # 传输本身（stdio 子进程 / http 客户端）由连接池按清单分派，
        # 这里只补一条传输特有的预算，治理链一个字都不改。
        timeout = min(timeout, settings.mcp_http_timeout_seconds)
    pool = get_mcp_pool()
    # 清单里已经没有的服务器，池里那条连接一并关掉。
    # 连接器不在环境清单里，跳过 reconcile，否则每次调用都会把池里的连接关掉。
    if server_override is None:
        await pool.reconcile(known_server_names())

    with span(
        "mcp.call",
        **{"mcp.server": server_name, "mcp.tool": remote_tool, "mcp.transport": server.transport},
    ) as current:
        try:
            async with pool.session(server_name, server, timeout=timeout) as client:
                result = await asyncio.wait_for(client.call_tool(remote_tool, arguments), timeout=timeout)
        except TimeoutError as exc:
            # 响应可能还在路上，连接不能复用
            await pool.reset(server_name)
            raise AppError(
                ErrorCode.TOOL_TIMEOUT,
                f"MCP 调用超时（{timeout}s）",
                status_code=504,
            ) from exc
        except McpError as exc:
            logger.warning(
                "mcp call failed",
                extra={"fields": {"tool": tool.name, "server": server_name, "error": exc.message}},
            )
            raise AppError(
                ErrorCode.MCP_ERROR,
                f"MCP 调用失败：{exc.message}",
                status_code=502,
            ) from exc

        current.set_attribute("mcp.is_error", result.is_error)
        if result.is_error:
            detail = result.text()[:200]
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                f"MCP 工具返回错误：{detail}",
                status_code=502,
            )

        return {"content": result.content, "text": result.text()}


async def _execute_executor(
    tool: ToolDefinition,
    arguments: dict[str, Any],
    *,
    invocation_id: str | None,
    run_id: str | None,
    artifact_store: ArtifactStore | None,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
    directory_restricted: bool = False,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """在 Docker 容器里执行命令，并把产物登记下来。

    命令只能来自调用参数（`config.command_argument`，默认 `command`），
    工具定义里不允许写死命令——否则「注册工具」就又变成了一条任意命令通道。
    """
    config = tool.config or {}
    runtime = str(config.get("runtime") or "")
    argument_name = str(config.get("command_argument") or "command")
    command = arguments.get(argument_name)
    if not isinstance(command, str) or not command.strip():
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID,
            f"隔离执行器工具必须提供非空字符串参数 {argument_name}",
            status_code=422,
        )

    if runtime == "monty":
        if config.get("image"):
            raise AppError(
                ErrorCode.POLICY_DENIED,
                "runtime=monty 不使用镜像，请移除 config.image",
                status_code=403,
            )
        if config.get("inputs"):
            raise AppError(
                ErrorCode.POLICY_DENIED,
                "runtime=monty 不支持 inputs 文件挂载",
                status_code=403,
            )
        network = config.get("network")
        if network and str(network).strip().lower() != "none":
            raise AppError(
                ErrorCode.POLICY_DENIED,
                "runtime=monty 不支持网络策略",
                status_code=403,
            )
        if tool.name == "shell.exec" or directory_restricted:
            raise AppError(
                ErrorCode.POLICY_DENIED,
                "runtime=monty 不提供文件系统，不能用于 shell.exec 或工作区目录执行",
                status_code=403,
            )
        return await _execute_monty(
            command,
            timeout=min(
                float(tool.timeout_seconds or settings.executor_timeout_seconds),
                settings.executor_timeout_seconds,
            ),
            on_log=on_log,
        )

    workspace = None
    selected_image = config.get("image") or settings.executor_image
    if tool.name == "shell.exec" and agent_id and artifact_store is not None:
        db = artifact_store.db
        options = shell.shell_config(db, agent_id)
        if options.get("mode") == "workspace":
            if not shell.valid_grant(db.get(Agent, agent_id), options):
                raise shell.edit_required_error()
            if config.get("inputs") or tool.read_only or runtime != "shell":
                raise shell.offline_error()
            workspace = await asyncio.to_thread(shell.checked_root, options["grant"])
            directory_restricted = True
            selected_image = (
                settings.executor_node_image if options["runtime"] == "node" else settings.executor_image
            )
        elif options.get("mode") != "isolated":
            raise shell.disabled_error()
    image = validate_image(str(selected_image))
    timeout = min(
        float(tool.timeout_seconds or settings.executor_timeout_seconds),
        settings.executor_timeout_seconds,
    )

    # 输入文件：只能挂本租户登记过的产物，且一律只读。
    inputs: list[dict[str, str]] = []
    if artifact_store is not None and workspace is None:
        inputs = resolve_input_mounts(artifact_store, config, arguments, db=artifact_store.db, agent_id=agent_id)

    with span(
        "executor.run",
        **{"executor.runtime": runtime, "executor.image": image},
    ) as current:
        run = await ExecutorClient().run(
            tool_name=tool.name,
            runtime=runtime,
            command=command,
            image=image,
            timeout_seconds=timeout,
            inputs=inputs,
            on_log=on_log,
            require_offline=directory_restricted,
            **({"workspace_dir": workspace} if workspace is not None else {}),
        )
        current.set_attribute("executor.status", run.status)
        if run.exit_code is not None:
            current.set_attribute("executor.exit_code", run.exit_code)
        current.set_attribute("executor.artifacts", len(run.artifacts))

    logger.info(
        "executor run finished",
        extra={
            "fields": {
                "tool": tool.name,
                "status": run.status,
                "exit_code": run.exit_code,
                "duration_ms": run.duration_ms,
                "artifacts": len(run.artifacts),
            }
        },
    )

    try:
        if run.status == "timeout":
            raise AppError(
                ErrorCode.TOOL_TIMEOUT,
                f"容器执行超时（{timeout:g}s）",
                status_code=504,
            )
        if run.status != "succeeded":
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED,
                _failure_message(run),
                status_code=502,
            )

        # Project files persist in place. Never publish an existing output/ as new artifacts.
        collected = collect_from_workspace(run.workspace_dir, run.artifacts) if workspace is None else []
        rows = []
        if artifact_store is not None and invocation_id and run_id:
            try:
                rows = artifact_store.persist(
                    invocation_id=invocation_id,
                    run_id=run_id,
                    tool_name=tool.name,
                    artifacts=collected,
                )
            except OSError as exc:
                logger.exception(
                    "artifact persist failed",
                    extra={"fields": {"tool": tool.name, "invocation_id": invocation_id}},
                )
                raise AppError(
                    ErrorCode.TOOL_EXECUTION_FAILED,
                    "命令已执行，但产物写入失败",
                    status_code=500,
                ) from exc

        stored = {row.path: row for row in rows}
        artifacts_payload = []
        for item in collected:
            entry: dict[str, Any] = {
                "path": item.relative_path,
                "size": item.size,
                "sha256": item.sha256,
            }
            row = stored.get(item.relative_path)
            if row is not None:
                entry["artifact_id"] = row.id
            artifacts_payload.append(entry)

        result: dict[str, Any] = {
            "exit_code": run.exit_code,
            "stdout": run.stdout,
            "stderr": run.stderr,
            "stdout_truncated": run.stdout_truncated,
            "stderr_truncated": run.stderr_truncated,
            # 该流是不是二进制。为 true 时 stdout/stderr 里**没有原始内容**，
            # 只有一句固定说明——原始字节不进工具结果，更不进模型上下文。
            "stdout_binary": run.stdout_binary,
            "stderr_binary": run.stderr_binary,
            "duration_ms": run.duration_ms,
            "artifacts": artifacts_payload,
        }
        if run.violations:
            result["violations"] = [
                {
                    "time": violation.time,
                    "protocol": violation.protocol,
                    "method": violation.method,
                    "user": violation.user,
                    "host": violation.host,
                    "port": violation.port,
                    "reason": violation.reason,
                }
                for violation in run.violations
            ]
        return result
    finally:
        # 工作目录里有本次调用的临时文件，无论成败都清掉。
        if workspace is None:
            shutil.rmtree(run.workspace_dir, ignore_errors=True)


async def _unused_monty_tool(name: str, arguments: dict[str, Any]) -> Any:
    raise RuntimeError(f"runtime=monty 不提供工具调用：{name}")


async def _execute_monty(
    command: str,
    *,
    timeout: float,
    on_log: Callable[[ExecutorLogLine], None] | None = None,
) -> dict[str, Any]:
    """在 Monty 语言级沙箱里执行纯计算 Python（不挂文件、不联网、不调工具）。"""

    def on_output(stream: str, text: str) -> None:
        if on_log is not None:
            on_log(ExecutorLogLine(stream=stream, text=text))

    started = time.monotonic()
    result = await code_mode.run_code_mode(
        code=command,
        allowed_tools=[],
        invoke=_unused_monty_tool,
        on_output=on_output,
        timeout_seconds=timeout,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    stderr = str(result.get("stderr") or "")
    error = result.get("error")
    if error:
        stderr = f"{stderr}\n{error}".strip()
    return {
        "exit_code": 0 if result.get("ok") else 1,
        "stdout": str(result.get("stdout") or ""),
        "stderr": stderr,
        "stdout_truncated": False,
        "stderr_truncated": False,
        "stdout_binary": False,
        "stderr_binary": False,
        "duration_ms": duration_ms,
        "artifacts": [],
        "result": result.get("result"),
    }


def _failure_message(run: ExecutorRun) -> str:
    detail = run.stderr.strip()
    if len(detail) > 800:
        detail = "…" + detail[-800:]
    prefix = f"命令执行失败（exit code {run.exit_code}）" if run.exit_code is not None else "命令执行失败"
    return f"{prefix}：{detail}" if detail else prefix
