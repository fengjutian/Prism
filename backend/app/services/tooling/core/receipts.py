"""Run-scoped effect journal. The provider's tool call ID is deliberately not part of the key."""

import hashlib
import json

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.core.tenancy import current_tenant
from app.models.entities import Agent, ToolInvocation, ToolReceipt
from app.services.tooling.workspace.local_directory import read_local_file

FILES = {
    "workspace.managed_write",
    "workspace.managed_edit",
    "workspace.managed_deliver",
    "local_directory.create",
    "local_directory.modify",
    "local_directory.edit",
    "local_directory.move",
    "local_directory.mkdir",
    "local_directory.download",
}
EFFECTS = FILES | {
    "spawn_subagent",
    "spawn_subagents",
    "git.commit",
    "git.push",
    "media.generate_image",
    "media.generate_video",
    "media.generate_audio",
    "memory_save",
    "cronjob.create",
    "cronjob.update",
    "cronjob.delete",
}


def verify_local_receipt(db, original):
    checkpoint = original.file_checkpoint or {}
    agent = db.get(Agent, original.agent_id, populate_existing=True) if original.agent_id else None
    if (
        agent
        and agent.local_directory_access == "edit"
        and agent.local_directory_grant_key
        and agent.local_directory_grant_key == checkpoint.get("grant_key")
        and not checkpoint.get("rewound")
        and checkpoint.get("path") == original.arguments.get("path")
        and isinstance(checkpoint.get("path"), str)
    ):
        try:
            current = read_local_file({"path": checkpoint["path"]}, grant_key=agent.local_directory_grant_key)
        except AppError:
            current = None
        if current is not None and current["text"] == checkpoint.get("after"):
            return
    raise AppError(ErrorCode.CONFLICT, "无法核实上次文件写入结果，请检查目录授权和文件内容。", status_code=409)


def operation_field(tool):
    if tool.execution_type != "mcp" or tool.read_only:
        return None
    schema = getattr(tool, "input_schema", None) or {}
    field = schema.get("x-prism-idempotency-key")
    if field is None:
        return None
    if not isinstance(field, str) or field in {"", "status"} or field not in (schema.get("properties") or {}):
        raise AppError(ErrorCode.VALIDATION_ERROR, "工具业务键配置无效。", status_code=422)
    return field


def reserve(db, invocation, tool):
    name = invocation.tool_name
    if not invocation.run_id or (name not in EFFECTS and (tool.execution_type == "builtin" or tool.read_only)):
        return None, None
    args = dict(invocation.arguments)
    if name == "workspace.managed_write":
        args.setdefault("encoding", "utf-8")
    identity = [current_tenant(), invocation.run_id, invocation.agent_id, invocation.conversation_id]
    key = hashlib.sha256(
        json.dumps([*identity, name, args], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    resource = ""
    field = operation_field(tool)
    if field:
        operation = args.get(field)
        if not isinstance(operation, str) or not operation.strip() or len(operation) > 200:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "工具业务键必须为非空字符串且不超过 200 个字符。", status_code=422
            )
        principal = principal_var.get()
        scope = [
            "mcp-operation-v1",
            current_tenant(),
            invocation.agent_id,
            invocation.conversation_id,
            getattr(principal, "user_id", None),
            getattr(principal, "key_id", None),
            tool.id,
            name,
            field,
            operation,
        ]
        key = hashlib.sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()
        # Bind the business key to one payload and one remote destination.
        resource = hashlib.sha256(json.dumps([tool.config, args], sort_keys=True).encode()).hexdigest()
    elif name in FILES:
        resource = hashlib.sha256(json.dumps([*identity, args.get("path", "")]).encode()).hexdigest()
    receipt = ToolReceipt(id=key, run_id=invocation.run_id, invocation_id=invocation.id, resource=resource)
    try:
        with db.begin_nested():
            db.add(receipt)
            db.flush()
    except IntegrityError:
        prior = db.get(ToolReceipt, key, populate_existing=True)
        if field and prior and prior.resource != resource:
            raise AppError(
                ErrorCode.CONFLICT, "该业务键已用于其他参数或目标，请核实原操作。", status_code=409
            ) from None
        if field and prior and prior.review == "applied":
            raise AppError(ErrorCode.CONFLICT, "外部操作已核实生效，请勿重复执行。", status_code=409) from None
        original = db.get(ToolInvocation, prior.invocation_id, populate_existing=True) if prior else None
        if original and original.status == "succeeded" and original.id != invocation.id:
            if name in {"local_directory.create", "local_directory.modify", "local_directory.edit"}:
                verify_local_receipt(db, original)
            return None, original
        raise AppError(
            ErrorCode.CONFLICT,
            "相同操作正在执行或结果尚未确认，已阻止重复执行。请先核实操作结果。",
            status_code=409,
        ) from None
    invocation.status = "running"
    db.commit()
    return receipt, None


def finish_receipt(db, receipt, invocation):
    if receipt and receipt.resource and invocation.tool_name in FILES - {"workspace.managed_deliver"}:
        db.execute(
            delete(ToolReceipt).where(
                ToolReceipt.resource == receipt.resource,
                ToolReceipt.id != receipt.id,
                ToolReceipt.invocation_id.in_(
                    select(ToolInvocation.id).where(
                        ToolInvocation.run_id == invocation.run_id, ToolInvocation.status == "succeeded"
                    )
                ),
            )
        )
