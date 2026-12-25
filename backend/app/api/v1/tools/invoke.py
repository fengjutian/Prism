"""Agent 视角的可用工具与受控调用。

两个端点都按 **Agent** 授权：`list` 走 `read` 权限，`invoke` 走 `invoke:tools`。
真正执行在 `ToolGateway` 里（策略裁决 → 审批 → 执行 → 审计），这里只负责把
HTTP 请求翻译成一次调用，并把产物索引一起返回。
"""

from __future__ import annotations

import shutil
from importlib.util import find_spec
from uuid import uuid4

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS, INVOKE_ERRORS
from app.api.deps import require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.pagination import PageParams
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import run_id_var
from app.core.security import INVOKE_TOOLS, READ, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, Run, ToolArtifact, ToolDefinition
from app.schemas.dto import (
    AgentToolRead,
    Page,
    ToolArtifactRead,
    ToolInvokeRequest,
    ToolInvokeResponse,
    as_read,
)
from app.services.execution.run_analysis import tool_snapshot
from app.services.governance import abac
from app.services.governance.policy import PolicyEngine
from app.services.knowledge_base import ocr
from app.services.tooling import metadata as tool_metadata
from app.services.tooling.builtin import scoped
from app.services.tooling.core.categories import tool_classification
from app.services.tooling.core.gateway import ToolGateway
from app.services.tooling.core.offload import ARTIFACT_TOOL_NAMES
from app.services.tooling.office import local_catalog, secure_archive
from app.services.tooling.workspace.shell import shell_config

router = APIRouter()


class ToolCenterItem(AgentToolRead):
    category: str
    access_kit: str | None = None
    access_kit_size: int = 0
    access_kits: dict[str, int] | None = None
    read_only: bool
    requires_approval: bool
    missing_dependencies: list[str]


def _dependencies(tools):
    """Probe only host programs used by the corresponding registered builtins, once per page."""
    missing = {}
    checked = {}
    for tool in tools:
        if tool.execution_type != "builtin":
            continue
        name = tool.name
        programs = ()
        if name in local_catalog.quality_catalog.RENDER:
            checked["Playwright"] = find_spec("playwright") is not None
            checked["BROWSER_ENABLED"] = settings.browser_enabled
            programs = ("Playwright", "BROWSER_ENABLED")
        elif name in local_catalog.ARCHIVES:
            if "7-Zip" not in checked:
                try:
                    secure_archive.binary()
                    checked["7-Zip"] = True
                except AppError:
                    checked["7-Zip"] = False
            programs = ("7-Zip",)
        elif name in local_catalog.EXTENSIONS and name.split(".", 1)[0] in {
            "pdf",
            "word",
            "excel",
            "ppt",
            "ocr",
        }:
            checked["pypdf"] = find_spec("pypdf") is not None
            checked["Pillow"] = find_spec("PIL") is not None
            checked["defusedxml"] = find_spec("defusedxml") is not None
            programs = ("pypdf", "Pillow", "defusedxml")
        elif name.startswith("video.") and name in local_catalog.TOOLS:
            programs = ("ffprobe",) if name == "video.info" else ("ffprobe", "ffmpeg")
        elif name.startswith("audio.") and name in local_catalog.TOOLS:
            programs = ("ffprobe",) if name == "audio.info" else ("ffprobe", "ffmpeg")
        elif name == "convert.office_pdf":
            programs = ("soffice",)
        elif (
            name in local_catalog.advanced_catalog.TOOLS or name in local_catalog.pro_catalog.TOOLS
        ) and name.startswith(("pdf.", "image.", "ocr.")):
            if name.startswith("ocr.") or name == "pdf.searchable":
                if "RapidOCR" not in checked:
                    checked["RapidOCR"] = isinstance(ocr.get_ocr_provider(), ocr.LocalOcrProvider)
                programs = ("RapidOCR",)
            if name.startswith("pdf."):
                checked["PyMuPDF"] = find_spec("pymupdf") is not None
                programs += ("PyMuPDF",)
            if name.endswith(".ocr"):
                if "OCR" not in checked:
                    checked["OCR"] = bool(ocr.ocr_status()["available"])
                programs += ("OCR",)
        elif name.startswith("shell.go."):
            programs = ("go",)
        elif name.startswith("shell.rust."):
            programs = ("cargo",)
        for executable in programs:
            if executable not in checked:
                checked[executable] = bool(shutil.which(executable))
        missing[name] = [exe for exe in programs if not checked[exe]]
    return missing


@router.get("/agents/{agent_id}/replication-preflight")
def replication_preflight(
    agent_id: str,
    mode: str = "craft",
    conversation_id: str | None = None,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, _principal, action="read", resource_type="agent", resource=agent)
    engine = PolicyEngine(db)
    snapshot = None
    if conversation_id:
        conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
        abac.enforce(db, _principal, action="read", resource_type="conversation", resource=conversation)
        if conversation.agent_id != agent.id:
            raise AppError(ErrorCode.NOT_FOUND, "Conversation not found", status_code=404)
        mode = conversation.mode
        run_id = db.scalar(
            select(Run.id)
            .where(Run.agent_id == agent.id, Run.conversation_id == conversation_id)
            .order_by(Run.started_at.desc(), Run.id.desc())
            .limit(1)
        )
        if run_id:
            snapshot = tool_snapshot(db, run_id)
    checks = []
    for name in (
        "browser.navigate",
        "browser.dom_tree",
        "local_directory.create",
        "local_directory.modify",
        "workspace.preview.start",
        "shell.exec",
    ):
        tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == name))
        reason, stage = "工具未注册", "registration"
        if tool:
            decision = engine.evaluate_tool(agent_id=agent.id, tool=tool)
            if not tool.enabled:
                reason, stage = "工具已停用", "registration"
            elif not decision.allowed:
                reason, stage = decision.reason, "policy"
            elif agent.tool_names and name not in agent.tool_names:
                reason, stage = "当前 Agent 未绑定该工具", "binding"
            elif mode in {"ask", "plan"} and not tool.read_only:
                reason, stage = "当前模式仅允许只读工具", "mode"
            elif tool.requires_approval or decision.approval_flow_id or tool.approval_flow_id:
                reason, stage = "调用时需要审批", "approval"
            else:
                reason, stage = decision.reason, "ready"
        visibility = "unknown"
        if snapshot and snapshot["known"]:
            visibility = (
                "direct"
                if name in snapshot["direct"]
                else "deferred"
                if name in snapshot["deferred"]
                else "absent"
            )
        checks.append({"name": name, "stage": stage, "reason": reason, "visibility": visibility})
    return {"checks": checks, "last_run_id": snapshot["run_id"] if snapshot else None}


@router.get(
    "/agents/{agent_id}/tools",
    response_model=Page[ToolCenterItem],
    responses=CONFLICT_ERRORS,
)
def list_agent_tools(
    agent_id: str,
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")

    total = count_rows(db, ToolDefinition)
    tools = db.execute(
        select(ToolDefinition, tool_classification())
        .order_by(ToolDefinition.name)
        .limit(page.limit)
        .offset(page.offset)
    ).all()

    engine = PolicyEngine(db)
    items = []
    missing = _dependencies([tool for tool, _ in tools])
    for tool, category in tools:
        family = tool_metadata.FAMILY_BY_NAME.get(tool.name) if tool.execution_type == "builtin" else None
        metadata = {
            "access_kit": family.kit if family else None,
            "access_kits": tool_metadata.ACCESS_KITS[tool.name] if family else None,
            "access_kit_size": tool_metadata.KIT_SIZES[family.kit] if family else 0,
            "category": category,
            "read_only": tool.read_only,
            "requires_approval": bool(tool.requires_approval or tool.approval_flow_id),
            "missing_dependencies": missing.get(tool.name, []),
        }
        if not tool.enabled:
            items.append(
                ToolCenterItem(
                    **metadata,
                    name=tool.name,
                    description=tool.description,
                    execution_type=tool.execution_type,
                    enabled=False,
                    allowed=False,
                    reason="工具已停用",
                )
            )
            continue
        decision = engine.evaluate_tool(agent_id=agent_id, tool=tool)
        if decision.approval_flow_id:
            metadata["requires_approval"] = True
        config = shell_config(db, agent_id) if tool.name == "shell.exec" else {}
        description = tool.description
        if tool.execution_type == "builtin" and tool.name in scoped.TOOLS:
            choices = scoped.operations(agent_id, tool.name)
            if choices:
                description += " · " + ", ".join(choices)
        items.append(
            ToolCenterItem(
                **metadata,
                name=tool.name,
                description=description,
                execution_type=tool.execution_type,
                enabled=True,
                allowed=decision.allowed,
                reason=decision.reason,
                policy_blocked=decision.effect == "deny" and decision.rule_id is None,
                shell_mode=config.get("mode"),
                shell_runtime=config.get("runtime"),
            )
        )
    return Page[ToolCenterItem](
        items=as_read(ToolCenterItem, items), total=total, limit=page.limit, offset=page.offset
    )


@router.post(
    "/agents/{agent_id}/tools/{tool_name}/invoke",
    response_model=ToolInvokeResponse,
    responses=INVOKE_ERRORS,
)
async def invoke_agent_tool(
    agent_id: str,
    tool_name: str,
    payload: ToolInvokeRequest,
    _principal: Principal = Depends(require_permission(INVOKE_TOOLS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    # 直接调用工具同样属于「使用这个 Agent」：与发消息走同一道门，
    # 否则被 ABAC 拒绝的人可以借受限 Agent 的本地目录授权/个人连接器凭据执行工具。
    abac.enforce_agent_use(db, _principal, agent=agent)
    if tool_name in local_catalog.developer_catalog.WINDOWS:
        raise AppError(ErrorCode.POLICY_DENIED, "窗口操作需要审批，请在 Agent 对话中发起。", status_code=403)
    if tool_name in ARTIFACT_TOOL_NAMES:
        abac.enforce(db, _principal, action="read", resource_type="agent", resource=agent)
    if payload.conversation_id is not None:
        conversation = get_or_404(db, Conversation, payload.conversation_id, "Conversation")
        abac.enforce(db, _principal, action="read", resource_type="conversation", resource=conversation)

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
        select(ToolArtifact).where(ToolArtifact.invocation_id == outcome.invocation_id).order_by(ToolArtifact.path)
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
