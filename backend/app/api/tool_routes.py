"""V0.2 工具治理 API：注册表、策略规则、受控调用与审计查询。

治理结论在响应体中表达（``status`` / ``allowed``），HTTP 状态码只表示请求本身是否被处理——
被策略拒绝不是 API 错误，而是一次成功的治理决策。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import run_id_var
from app.core.security import INVOKE_TOOLS, READ, WRITE_POLICY, WRITE_TOOLS, Principal
from app.db.session import get_db
from app.models.entities import (
    Agent,
    ApprovalFlow,
    AuditAnchor,
    AuditLog,
    Conversation,
    PolicyRule,
    Run,
    ToolArtifact,
    ToolDefinition,
    ToolInvocation,
)
from app.schemas.dto import (
    AgentToolRead,
    ArtifactPreviewRead,
    AuditAnchorRead,
    AuditLogRead,
    AuditVerifyResult,
    ErrorEnvelope,
    McpSyncResult,
    Page,
    PluginRead,
    PolicyRuleCreate,
    PolicyRuleRead,
    ToolArtifactRead,
    ToolCreate,
    ToolInvocationRead,
    ToolInvokeRequest,
    ToolInvokeResponse,
    ToolRead,
    ToolUpdate,
)
from app.services import doc_edit
from app.services.artifacts import MAX_INPUTS, safe_input_target, stored_path
from app.services.audit import AuditService, prefix_condition
from app.services.audit_anchor import anchor_once, verify_with_anchors
from app.services.executor_policy import validate_network
from app.services.mcp_client import McpError, build_client
from app.services.mcp_servers import TRANSPORT_HTTP, resolve_mcp_server
from app.services.plugins import discover_plugins, find_plugin
from app.services.policy import PolicyEngine
from app.services.tooling.tool_gateway import ToolGateway
from app.services.tooling.tool_registry import ToolRegistry, assert_valid_schema

logger = logging.getLogger(__name__)

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_TOOL_ERRORS = {
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "资源冲突"},
}
_INVOKE_ERRORS = {
    **_TOOL_ERRORS,
    501: {"model": ErrorEnvelope, "description": "执行器不可用"},
    504: {"model": ErrorEnvelope, "description": "工具执行超时"},
}

router = APIRouter(prefix="/api/v1", tags=["tools"], dependencies=[Depends(get_principal)])


def _assert_approval_flow(db: Session, flow_id: str | None) -> None:
    """引用一个不存在的审批链是配置错误，不能静默放行。"""
    if flow_id and db.get(ApprovalFlow, flow_id) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "审批链不存在",
            status_code=422,
            details={"approval_flow_id": flow_id},
        )


# ---------------------------------------------------------------------------
# 工具注册表
# ---------------------------------------------------------------------------


def _assert_mcp_config(payload: ToolCreate) -> None:
    """MCP 工具必须引用运维声明过的服务器，不能自带命令行。"""
    if payload.execution_type != "mcp":
        return

    config = payload.config or {}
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
            f"MCP 服务器 {server_name} 未声明"
            "（既不在 MCP_SERVERS 里，也不在已安装的 MCP 服务器目录里）",
            status_code=422,
        )


def _assert_plugin_config(payload: ToolCreate) -> None:
    """插件工具只能引用插件目录里已有的插件名，不能自带命令行。

    和 MCP 同一条线：插件的位置与命令行是运维配置，接口这一侧只认名字。
    """
    if payload.execution_type != "plugin":
        return

    config = payload.config or {}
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


_EXECUTOR_RUNTIMES = frozenset({"shell", "python"})
_IMAGE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,199}$")
_COMMAND_ARGUMENT_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")


def _is_string_type(value: object) -> bool:
    return value == "string" or (isinstance(value, list) and "string" in value)


def _assert_executor_config(payload: ToolCreate) -> None:
    """隔离执行器工具只能在 config 里声明「运行时 + 镜像」，不能携带命令。

    命令必须来自调用参数：这样它才会经过 JSON Schema 校验、策略裁决与审计，
    而不是变成一条注册时就写死的任意命令通道。
    """
    if payload.execution_type != "executor":
        return

    config = payload.config or {}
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
            "execution_type=executor 时 config.runtime 必须是 shell 或 python",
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

    schema = payload.input_schema or {}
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


def _assert_executor_inputs(config: dict, schema: dict) -> None:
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
        if not isinstance(property_schema, dict) or not _is_string_type(
            property_schema.get("type")
        ):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"executor 工具的 input_schema 必须把 {argument} 声明为 string",
                status_code=422,
            )


def mcp_tool_name(server_name: str, remote_name: str) -> str:
    """把「服务器名 + 远程工具名」压成合法的本地工具名。"""
    raw = f"{server_name}.{remote_name}".lower()
    cleaned = re.sub(r"[^a-z0-9_.-]", "-", raw).strip("-.")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"mcp-{cleaned}"
    return cleaned[:64]


@router.post("/tools", response_model=ToolRead, status_code=status.HTTP_201_CREATED, responses=_TOOL_ERRORS)
def create_tool(
    payload: ToolCreate,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    registry = ToolRegistry(db)
    if registry.get_by_name(payload.name) is not None:
        raise AppError(ErrorCode.CONFLICT, f"工具 {payload.name} 已存在", status_code=409)

    # 注册时就校验 schema 本身合法，避免把坏契约存进库。
    assert_valid_schema(payload.input_schema)
    _assert_mcp_config(payload)
    _assert_executor_config(payload)
    _assert_plugin_config(payload)
    _assert_approval_flow(db, payload.approval_flow_id)

    tool = ToolDefinition(**payload.model_dump())
    db.add(tool)
    AuditService(db).record(
        action="tool.register",
        actor=principal_actor(principal),
        resource=f"tool:{payload.name}",
        decision="allow",
        reason="注册工具定义",
        detail={
            "execution_type": payload.execution_type,
            "permissions": payload.permissions,
            "timeout_seconds": payload.timeout_seconds,
        },
    )
    db.commit()
    db.refresh(tool)
    return tool


@router.get("/tools", response_model=Page[ToolRead])
def list_tools(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    total = count_rows(db, ToolDefinition)
    items = db.scalars(
        select(ToolDefinition).order_by(ToolDefinition.name).limit(limit).offset(offset)
    ).all()
    return Page[ToolRead](items=items, total=total, limit=limit, offset=offset)


# ---------------------------------------------------------------------------
# 本地插件
#
# 这两个路由必须排在 `/tools/{tool_id}` 前面：FastAPI 按注册顺序匹配，
# 否则 GET /tools/plugins 会被当成 tool_id="plugins" 去查工具。
# ---------------------------------------------------------------------------


@router.get("/tools/plugins", response_model=list[PluginRead])
def list_plugins(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出插件目录里已发现的插件，并标注本租户是否已经装上。

    插件本身由运维放在插件目录里；这里只做"发现 + 展示"，不做安装。
    """
    # 只认**插件类型**的工具行。以前这里取的是全部工具名，
    # 于是同名的内置工具（execution_type="builtin"）会被误判成
    # 「这个插件已经装上了」——插件目录里恰好有个和内置工具同名的
    # 插件时，前端会显示已安装，点注册却拿到 409。
    registered = {
        (row.config or {}).get("plugin")
        for row in db.scalars(
            select(ToolDefinition).where(ToolDefinition.execution_type == "plugin")
        ).all()
    }
    return [
        PluginRead(**spec.to_dict(), installed=spec.name in registered)
        for spec in discover_plugins()
    ]


@router.post(
    "/tools/plugins/{name}/register",
    response_model=ToolRead,
    status_code=status.HTTP_201_CREATED,
    responses=_TOOL_ERRORS,
)
def register_plugin(
    name: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """把插件注册进**当前租户**的工具表。

    注册只是让它出现在工具表里——和别的工具一样，默认被策略拒绝，
    还要显式加 allow 规则才能调用。
    """
    spec = find_plugin(name)
    if spec is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"插件 {name} 不在插件目录里（插件只能由运维放置）",
            status_code=404,
        )

    registry = ToolRegistry(db)
    if registry.get_by_name(spec.name) is not None:
        raise AppError(ErrorCode.CONFLICT, f"工具 {spec.name} 已存在", status_code=409)

    # 只存插件名：插件的位置与命令行由运维放在插件目录里。
    # renderer 是**展示提示**（前端内置渲染器名），不是路径也不是命令，
    # 存它不削弱上面那条安全边界；存下来是为了运行时能把渲染器
    # 随工具结果一起发给前端，而不用再回查插件目录。
    plugin_config: dict[str, object] = {"plugin": spec.name}
    if spec.renderer:
        plugin_config["renderer"] = spec.renderer

    tool = ToolDefinition(
        name=spec.name,
        description=spec.description,
        input_schema=spec.input_schema,
        permissions=spec.permissions,
        timeout_seconds=spec.timeout_seconds,
        execution_type="plugin",
        config=plugin_config,
        enabled=True,
        read_only=spec.read_only,
        requires_approval=spec.requires_approval,
    )
    db.add(tool)
    AuditService(db).record(
        action="tool.register",
        actor=principal_actor(principal),
        resource=f"tool:{spec.name}",
        decision="allow",
        reason="注册本地插件工具",
        detail={
            "execution_type": "plugin",
            "plugin": spec.name,
            "permissions": spec.permissions,
        },
    )
    db.commit()
    db.refresh(tool)
    return tool


@router.get("/tools/{tool_id}", response_model=ToolRead, responses=_TOOL_ERRORS)
def get_tool(
    tool_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return get_or_404(db, ToolDefinition, tool_id, "Tool")


@router.patch("/tools/{tool_id}", response_model=ToolRead, responses=_TOOL_ERRORS)
def update_tool(
    tool_id: str,
    payload: ToolUpdate,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    tool = get_or_404(db, ToolDefinition, tool_id, "Tool")
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    # exclude_none 会把「显式传 null 清除审批链」也一起吞掉，这里单独处理。
    if "approval_flow_id" in payload.model_fields_set:
        _assert_approval_flow(db, payload.approval_flow_id)
        tool.approval_flow_id = payload.approval_flow_id
        changes.pop("approval_flow_id", None)
    for key, value in changes.items():
        setattr(tool, key, value)
    AuditService(db).record(
        action="tool.update",
        actor=principal_actor(principal),
        resource=f"tool:{tool.name}",
        decision="allow",
        reason="更新工具定义",
        detail={"changed_fields": sorted(changes)},
    )
    db.commit()
    db.refresh(tool)
    return tool


# ---------------------------------------------------------------------------
# 策略规则
# ---------------------------------------------------------------------------


@router.post(
    "/policy-rules",
    response_model=PolicyRuleRead,
    status_code=status.HTTP_201_CREATED,
    responses=_TOOL_ERRORS,
)
def create_policy_rule(
    payload: PolicyRuleCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    if payload.agent_id is not None:
        get_or_404(db, Agent, payload.agent_id, "Agent")
    _assert_approval_flow(db, payload.approval_flow_id)

    rule = PolicyRule(**payload.model_dump())
    db.add(rule)
    AuditService(db).record(
        action="policy.create",
        actor=principal_actor(principal),
        resource=f"tool:{payload.tool_name}",
        decision=payload.effect,
        reason=payload.note or "创建策略规则",
        detail={
            "agent_id": payload.agent_id,
            "priority": payload.priority,
            "effect": payload.effect,
        },
    )
    db.commit()
    db.refresh(rule)
    return rule


@router.get("/policy-rules", response_model=Page[PolicyRuleRead])
def list_policy_rules(
    agent_id: str | None = Query(default=None),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = [PolicyRule.agent_id == agent_id] if agent_id else []
    total = count_rows(db, PolicyRule, *conditions)
    statement = select(PolicyRule)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(PolicyRule.priority.desc(), PolicyRule.id).limit(limit).offset(offset)
    ).all()
    return Page[PolicyRuleRead](items=items, total=total, limit=limit, offset=offset)


# ---------------------------------------------------------------------------
# Agent 视角的可用工具 + 受控调用
# ---------------------------------------------------------------------------


@router.get(
    "/agents/{agent_id}/tools",
    response_model=Page[AgentToolRead],
    responses=_TOOL_ERRORS,
)
def list_agent_tools(
    agent_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")

    total = count_rows(db, ToolDefinition)
    tools = db.scalars(
        select(ToolDefinition).order_by(ToolDefinition.name).limit(limit).offset(offset)
    ).all()

    engine = PolicyEngine(db)
    items = []
    for tool in tools:
        if not tool.enabled:
            items.append(
                AgentToolRead(
                    name=tool.name,
                    description=tool.description,
                    execution_type=tool.execution_type,
                    enabled=False,
                    allowed=False,
                    reason="工具已停用",
                )
            )
            continue
        decision = engine.evaluate(agent_id=agent_id, tool_name=tool.name)
        items.append(
            AgentToolRead(
                name=tool.name,
                description=tool.description,
                execution_type=tool.execution_type,
                enabled=True,
                allowed=decision.allowed,
                reason=decision.reason,
            )
        )
    return Page[AgentToolRead](items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/agents/{agent_id}/tools/{tool_name}/invoke",
    response_model=ToolInvokeResponse,
    responses=_INVOKE_ERRORS,
)
async def invoke_agent_tool(
    agent_id: str,
    tool_name: str,
    payload: ToolInvokeRequest,
    _principal: Principal = Depends(require_permission(INVOKE_TOOLS)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    if payload.conversation_id is not None:
        get_or_404(db, Conversation, payload.conversation_id, "Conversation")

    run_id = f"run_{uuid4().hex}"
    token = run_id_var.set(run_id)
    try:
        outcome = await ToolGateway(db).invoke(
            run_id=run_id,
            tool_name=tool_name,
            arguments=payload.arguments,
            agent_id=agent_id,
            conversation_id=payload.conversation_id,
        )
    finally:
        run_id_var.reset(token)

    stored_artifacts = db.scalars(
        select(ToolArtifact)
        .where(ToolArtifact.invocation_id == outcome.invocation_id)
        .order_by(ToolArtifact.path)
    ).all()

    return ToolInvokeResponse(
        run_id=run_id,
        invocation_id=outcome.invocation_id,
        tool_name=outcome.tool_name,
        status=outcome.status,
        allowed=outcome.allowed,
        reason=outcome.reason,
        result=outcome.result,
        error_code=outcome.error_code,
        error_message=outcome.error_message,
        approval_id=outcome.approval_id,
        artifacts=[ToolArtifactRead.model_validate(item) for item in stored_artifacts],
    )


# ---------------------------------------------------------------------------
# 审计与调用记录
# ---------------------------------------------------------------------------


@router.get("/tool-invocations", response_model=Page[ToolInvocationRead])
def list_tool_invocations(
    run_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = []
    if run_id:
        conditions.append(ToolInvocation.run_id == run_id)
    if tool_name:
        conditions.append(ToolInvocation.tool_name == tool_name)

    total = count_rows(db, ToolInvocation, *conditions)
    statement = select(ToolInvocation)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(ToolInvocation.started_at.desc(), ToolInvocation.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[ToolInvocationRead](items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/tool-invocations/{invocation_id}/artifacts",
    response_model=Page[ToolArtifactRead],
    responses=_TOOL_ERRORS,
)
def list_tool_artifacts(
    invocation_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出一次调用的产物索引（不返回文件内容）。"""
    get_or_404(db, ToolInvocation, invocation_id, "ToolInvocation")

    conditions = [ToolArtifact.invocation_id == invocation_id]
    total = count_rows(db, ToolArtifact, *conditions)
    items = db.scalars(
        select(ToolArtifact)
        .where(*conditions)
        .order_by(ToolArtifact.path)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[ToolArtifactRead](items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/artifacts",
    response_model=Page[ToolArtifactRead],
    responses=_TOOL_ERRORS,
)
def list_artifacts(
    run_id: str | None = Query(default=None),
    conversation_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出本租户的产物索引（不返回文件内容）。

    租户隔离由 ORM 强制过滤（`ToolArtifact` 是 `TenantScoped`），
    所以这个接口天然看不到别人的产物。
    """
    conditions = []
    if run_id:
        conditions.append(ToolArtifact.run_id == run_id)
    if conversation_id:
        conditions.append(ToolArtifact.run_id.in_(
            select(Run.id).where(
                Run.conversation_id == conversation_id,
                Run.tenant_id == ToolArtifact.tenant_id,
            )
        ))
    if tool_name:
        conditions.append(ToolArtifact.tool_name == tool_name)
    total = count_rows(db, ToolArtifact, *conditions)
    items = db.scalars(
        select(ToolArtifact)
        .where(*conditions)
        .order_by(ToolArtifact.created_at.desc(), ToolArtifact.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[ToolArtifactRead](items=items, total=total, limit=limit, offset=offset)


@router.get("/artifacts/{artifact_id}", response_model=ToolArtifactRead, responses=_TOOL_ERRORS)
def get_artifact(
    artifact_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return get_or_404(db, ToolArtifact, artifact_id, "Artifact")


@router.get(
    "/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    responses={404: {"model": ErrorEnvelope, "description": "产物不存在"}},
)
def download_artifact(
    artifact_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """下载产物文件。

    始终以 `application/octet-stream` + attachment 返回，避免把用户可控内容
    当 HTML 在同一 origin 下渲染。
    """
    artifact = get_or_404(db, ToolArtifact, artifact_id, "Artifact")
    path = stored_path(artifact)
    if path is None:
        raise AppError(
            ErrorCode.ARTIFACT_NOT_FOUND,
            "产物文件不存在或已被清理",
            status_code=404,
        )
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=Path(artifact.path).name,
    )


@router.get(
    "/artifacts/{artifact_id}/preview",
    response_model=ArtifactPreviewRead,
    responses={404: {"model": ErrorEnvelope, "description": "产物不存在"}},
)
def preview_artifact(
    artifact_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """把产物转成 Markdown，给界面做在线预览。

    当前只支持 Word（.docx）。服务端没装 python-docx 时返回 422 而不是 500——
    「装个依赖就好了」不该以崩溃的形式出现。
    """
    artifact = get_or_404(db, ToolArtifact, artifact_id, "Artifact")
    path = stored_path(artifact)
    if path is None:
        raise AppError(
            ErrorCode.ARTIFACT_NOT_FOUND,
            "产物文件不存在或已被清理",
            status_code=404,
        )
    filename = Path(artifact.path).name
    if not doc_edit.is_previewable(filename):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"暂不支持预览 {filename}（目前支持 Word 文档 .docx）",
            status_code=422,
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise AppError(
            ErrorCode.ARTIFACT_NOT_FOUND, "产物文件读不出来", status_code=404
        ) from exc
    try:
        markdown = doc_edit.preview_markdown(data, filename)
    except doc_edit.DocConversionError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, f"文档转换失败：{exc}", status_code=422
        ) from exc
    if markdown is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "服务端缺少 python-docx，无法预览 Word 文档",
            status_code=422,
        )
    return ArtifactPreviewRead(
        artifact_id=artifact.id,
        filename=filename,
        format=Path(filename).suffix.lstrip(".").lower(),
        markdown=markdown,
    )


@router.get("/audit-logs/verify", response_model=AuditVerifyResult)
def verify_audit_logs(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """校验当前租户的审计哈希链（含外部锚点），指出首个断裂点。"""
    report = verify_with_anchors(db)
    return AuditVerifyResult(
        valid=report.valid,
        checked=report.chain.checked,
        legacy=report.chain.legacy,
        broken_at=report.chain.broken_at,
        reason=report.chain.reason,
        anchored_seq=report.anchored_seq,
        anchor_count=report.anchor_count,
        anchors_valid=report.anchors_valid,
        anchors_pending=report.pending,
        anchor_broken_at=report.anchor_broken_at,
    )


@router.post(
    "/audit-logs/anchor",
    response_model=AuditAnchorRead,
    status_code=status.HTTP_201_CREATED,
    responses=_TOOL_ERRORS,
)
def anchor_audit_logs(
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """立即把当前链头锚定一次（运维手动触发）。

    锚定本身会写一条 `audit.anchor`，链头随之前进；因此连续调用会锚到新的链头。
    同一个链头被并发锚定时由唯一约束兜底，不会产生重复行。
    """
    anchor = anchor_once(db, actor=principal_actor(principal))
    if anchor is None:
        raise AppError(ErrorCode.NOT_FOUND, "当前没有可锚定的审计记录", status_code=404)
    return anchor


@router.get(
    "/audit-logs/anchors",
    response_model=list[AuditAnchorRead],
    responses=_TOOL_ERRORS,
)
def list_audit_anchors(
    limit: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """最近的锚定记录（新的在前）。"""
    return db.scalars(
        select(AuditAnchor)
        .order_by(AuditAnchor.created_at.desc(), AuditAnchor.id)
        .limit(limit)
    ).all()


@router.get("/audit-logs/actions", response_model=list[str])
def list_audit_actions(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """本租户已出现过的审计动作清单。

    给界面做下拉用。**由实际数据生成**，而不是硬编码一份常量表——
    硬编码会跟实现漂移（新增动作时忘了改常量，界面上就选不到）。
    """
    rows = db.scalars(select(AuditLog.action).distinct()).all()
    return sorted(rows)


@router.get("/audit-logs", response_model=Page[AuditLogRead])
def list_audit_logs(
    run_id: str | None = Query(default=None),
    action: str | None = Query(default=None, description="动作前缀，例如 tool. 匹配所有 tool.* 动作"),
    resource: str | None = Query(default=None, description="资源前缀，例如 tool:echo"),
    actor: str | None = Query(default=None, description="操作者前缀，例如 key:"),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出审计事件。

    `action` / `resource` / `actor` 都是**前缀匹配**（`run_id` 是精确匹配）：
    动作名有几十种，按前缀才能一次看全一族。通配符 `%` / `_` 会被转义，
    搜 `%` 不会变成"匹配所有"。
    """
    conditions = []
    if run_id:
        conditions.append(AuditLog.run_id == run_id)
    if action:
        conditions.append(prefix_condition(AuditLog.action, action))
    if resource:
        conditions.append(prefix_condition(AuditLog.resource, resource))
    if actor:
        conditions.append(prefix_condition(AuditLog.actor, actor))

    total = count_rows(db, AuditLog, *conditions)
    statement = select(AuditLog)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(AuditLog.created_at.desc(), AuditLog.id).limit(limit).offset(offset)
    ).all()
    return Page[AuditLogRead](items=items, total=total, limit=limit, offset=offset)


# ---------------------------------------------------------------------------
# MCP
# ---------------------------------------------------------------------------


@router.post(
    "/mcp/servers/{server_name}/sync",
    response_model=McpSyncResult,
    responses=_TOOL_ERRORS,
)
async def sync_mcp_server(
    server_name: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """把某个 MCP 服务器上的工具同步进注册表。

    同步进来的工具依然完整走「注册表 → Schema → Policy → 审计 → 执行」，
    而且 MCP 服务器本身只能由运维在 `MCP_SERVERS` 里声明，或由平台超管
    从 MCP 市场装进受管目录。
    """
    server = resolve_mcp_server(server_name)
    if server is None:
        raise AppError(ErrorCode.NOT_FOUND, f"MCP 服务器 {server_name} 未配置", status_code=404)

    # 按传输各用各的上限：http 的单请求上限与 stdio 的整体上限不是一回事。
    if server.transport == TRANSPORT_HTTP:
        timeout = min(settings.mcp_http_timeout_seconds, server.timeout_seconds)
    else:
        timeout = min(settings.mcp_timeout_seconds, server.timeout_seconds)
    # 按传输选客户端：stdio 起子进程，streamable-http 发 HTTP 请求。
    client = build_client(server, timeout=timeout)
    try:
        await asyncio.wait_for(client.start(), timeout=timeout)
        remote_tools = await asyncio.wait_for(client.list_tools(), timeout=timeout)
    except TimeoutError as exc:
        raise AppError(ErrorCode.TOOL_TIMEOUT, "列举 MCP 工具超时", status_code=504) from exc
    except McpError as exc:
        raise AppError(
            ErrorCode.MCP_ERROR, f"连接 MCP 服务器失败：{exc.message}", status_code=502
        ) from exc
    finally:
        with contextlib.suppress(Exception):
            await asyncio.shield(client.close())

    registry = ToolRegistry(db)
    audit = AuditService(db)
    result = McpSyncResult(server=server_name)
    pending: list[ToolDefinition] = []

    for remote in remote_tools:
        name = mcp_tool_name(server_name, remote.name)
        try:
            assert_valid_schema(remote.input_schema)
        except AppError as exc:
            result.skipped.append(f"{remote.name}: {exc.message}")
            continue

        tool = registry.get_by_name(name)
        action = "tool.update" if tool is not None else "tool.register"
        if tool is None:
            tool = ToolDefinition(name=name)
            db.add(tool)

        tool.description = remote.description
        tool.input_schema = remote.input_schema
        tool.execution_type = "mcp"
        tool.config = {"server": server_name, "tool": remote.name}
        audit.record(
            action=action,
            actor=principal_actor(principal),
            resource=f"tool:{name}",
            decision="allow",
            reason=f"同步 MCP 服务器 {server_name}",
            detail={"server": server_name, "remote_tool": remote.name},
        )
        pending.append(tool)

    db.commit()
    result.registered = [ToolRead.model_validate(tool) for tool in pending]
    return result
