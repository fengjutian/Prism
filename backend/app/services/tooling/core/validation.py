"""工具注册时的配置校验：MCP / 本地插件 / 隔离执行器。

这些检查原先挤在 `tool_routes.py` 里（约 200 行），但它们校验的是**注册表的数据
契约**，跟 HTTP 没关系：换个入口注册工具（CLI、导入脚本、市场安装）同样要成立。
放在服务层，路由只剩一行调用。
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import ApprovalFlow
from app.services.artifacts.service import MAX_INPUTS, safe_input_target
from app.services.execution.executor_policy import validate_network
from app.services.integrations.mcp_servers import resolve_mcp_server
from app.services.integrations.plugins import find_plugin

_EXECUTOR_RUNTIMES = frozenset({"shell", "python", "monty"})
_IMAGE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,199}$")
_COMMAND_ARGUMENT_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")


def assert_approval_flow(db: Session, flow_id: str | None) -> None:
    """引用一个不存在的审批链是配置错误，不能静默放行。"""
    if flow_id and db.get(ApprovalFlow, flow_id) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "审批链不存在",
            status_code=422,
            details={"approval_flow_id": flow_id},
        )


def assert_mcp_config(execution_type: str, config: dict[str, Any] | None) -> None:
    """MCP 工具必须引用运维声明过的服务器，不能自带命令行。"""
    if execution_type != "mcp":
        return

    config = config or {}
    server_name = config.get("server")
    if not server_name:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "execution_type=mcp 时必须提供 config.server",
            status_code=422,
        )
    if resolve_mcp_server(server_name) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 服务器 {server_name} 未声明（既不在 MCP_SERVERS 里，也不在已安装的 MCP 服务器目录里）",
            status_code=422,
        )


def assert_plugin_config(execution_type: str, config: dict[str, Any] | None) -> None:
    """插件工具只能引用插件目录里已有的插件名，不能自带命令行。

    和 MCP 同一条线：插件的位置与命令行是运维配置，接口这一侧只认名字。
    """
    if execution_type != "plugin":
        return

    config = config or {}
    plugin_name = config.get("plugin")
    if not plugin_name or not isinstance(plugin_name, str):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "execution_type=plugin 时必须提供 config.plugin",
            status_code=422,
        )
    if find_plugin(plugin_name) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件 {plugin_name} 不在插件目录里（插件只能由运维放置）",
            status_code=422,
        )


def _is_string_type(value: object) -> bool:
    return value == "string" or (isinstance(value, list) and "string" in value)


def assert_executor_config(
    execution_type: str,
    config: dict[str, Any] | None,
    input_schema: dict[str, Any] | None,
) -> None:
    """隔离执行器工具只能在 config 里声明「运行时 + 镜像」，不能携带命令。

    命令必须来自调用参数：这样它才会经过 JSON Schema 校验、策略裁决与审计，
    而不是变成一条注册时就写死的任意命令通道。
    """
    if execution_type != "executor":
        return

    config = config or {}
    forbidden = sorted({"command", "argv", "cmd"} & set(config))
    if forbidden:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"executor 工具的 config 不允许携带命令字段（{', '.join(forbidden)}）；命令必须来自调用参数",
            status_code=422,
        )

    runtime = config.get("runtime")
    if runtime not in _EXECUTOR_RUNTIMES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "execution_type=executor 时 config.runtime 必须是 shell、python 或 monty",
            status_code=422,
        )

    if runtime == "monty":
        # language-level sandbox：没有文件系统、网络和镜像。配置了这些能力就是
        # 想让它做做不到的事，必须显式失败，不能静默忽略。
        if config.get("image"):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "runtime=monty 不使用镜像，请移除 config.image",
                status_code=422,
            )
        if config.get("inputs"):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "runtime=monty 不支持 inputs 文件挂载",
                status_code=422,
            )
        network = config.get("network")
        if network and str(network).strip().lower() != "none":
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "runtime=monty 不支持网络策略",
                status_code=422,
            )

    image = config.get("image")
    if image is not None and (not isinstance(image, str) or not _IMAGE_PATTERN.match(image)):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "config.image 不是合法的镜像引用（只允许字母、数字和 . _ - / : @，且不能以 - 开头）",
            status_code=422,
        )

    # 网络：可以在注册时就挑一个白名单里的网络。校验放在这里，是为了让
    # 配置错误当场暴露，而不是等到某次调用才失败。
    # 白名单收紧后，执行时还会再校验一次（老工具必须立刻失效）。
    if "network" in config:
        validate_network(config.get("network"))

    argument_name = config.get("command_argument", "command")
    if not isinstance(argument_name, str) or not _COMMAND_ARGUMENT_PATTERN.match(argument_name):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "config.command_argument 必须匹配 ^[a-z_][a-z0-9_]{0,63}$",
            status_code=422,
        )

    schema = input_schema or {}
    properties = schema.get("properties")
    property_schema = properties.get(argument_name) if isinstance(properties, dict) else None
    if not isinstance(property_schema, dict) or not _is_string_type(property_schema.get("type")):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"executor 工具的 input_schema 必须把 {argument_name} 声明为 string",
            status_code=422,
        )
    required = schema.get("required")
    if not isinstance(required, list) or argument_name not in required:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"executor 工具的 input_schema 必须把 {argument_name} 列为必填",
            status_code=422,
        )

    _assert_executor_inputs(config, schema)


def _assert_executor_inputs(config: dict[str, Any], schema: dict[str, Any]) -> None:
    """校验 config.inputs 的声明。

    每项形如 `{"argument": "file_id", "target": "input/data.csv", "required": true}`：
    `argument` 是工具参数名（模型把产物 id 放在这里），`target` 是容器内
    /workspace 下的相对路径。注册时就校验一遍，别等到执行时才报错。
    """
    declarations = config.get("inputs")
    if declarations is None:
        return
    if not isinstance(declarations, list):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "config.inputs 必须是数组",
            status_code=422,
        )
    if len(declarations) > MAX_INPUTS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"config.inputs 最多 {MAX_INPUTS} 项",
            status_code=422,
        )

    properties = schema.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    seen_targets: set[str] = set()

    for item in declarations:
        if not isinstance(item, dict):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "config.inputs 的每一项必须是对象",
                status_code=422,
            )
        argument = item.get("argument")
        if not isinstance(argument, str) or not _COMMAND_ARGUMENT_PATTERN.match(argument):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "config.inputs 的 argument 必须匹配 ^[a-z_][a-z0-9_]{0,63}$",
                status_code=422,
            )
        target = safe_input_target(str(item.get("target") or ""))
        if target is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "config.inputs 的 target 必须是 /workspace 下的安全相对路径（不能含 .. 或盘符）",
                status_code=422,
            )
        if target in seen_targets:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"config.inputs 的 target 重复：{target}",
                status_code=422,
            )
        seen_targets.add(target)

        # 承载产物的参数必须在 schema 里声明为 string，否则模型传不了 id
        property_schema = properties.get(argument)
        if not isinstance(property_schema, dict) or not _is_string_type(property_schema.get("type")):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"executor 工具的 input_schema 必须把 {argument} 声明为 string",
                status_code=422,
            )


def assert_tool_config(
    *,
    db: Session,
    execution_type: str,
    config: dict[str, Any] | None,
    input_schema: dict[str, Any] | None,
    approval_flow_id: str | None,
) -> None:
    """注册工具时的全部配置校验。顺序固定：先形状（mcp/executor/plugin），再引用。"""
    assert_mcp_config(execution_type, config)
    assert_executor_config(execution_type, config, input_schema)
    assert_plugin_config(execution_type, config)
    assert_approval_flow(db, approval_flow_id)
