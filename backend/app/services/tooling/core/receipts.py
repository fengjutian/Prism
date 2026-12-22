"""Run-scoped effect journal. The provider's tool call ID is deliberately not part of the key."""

import hashlib
import json

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import ToolInvocation, ToolReceipt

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
    if name in FILES:
        resource = hashlib.sha256(json.dumps([*identity, args.get("path", "")]).encode()).hexdigest()
    receipt = ToolReceipt(id=key, run_id=invocation.run_id, invocation_id=invocation.id, resource=resource)
    try:
        with db.begin_nested():
            db.add(receipt)
            db.flush()
    except IntegrityError:
        prior = db.get(ToolReceipt, key)
        original = db.get(ToolInvocation, prior.invocation_id) if prior else None
        if original and original.status == "succeeded" and original.id != invocation.id:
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
    if receipt and receipt.resource and invocation.tool_name != "workspace.managed_deliver":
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
