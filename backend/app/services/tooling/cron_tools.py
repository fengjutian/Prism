"""内置工具 ``cronjob.*``：让 Agent 自己排定时任务。

移植自 Octop 的 host tools（`cronjob_list/get/create/update/delete/run_now`）。
我们的取舍：

- 只做 list / create / update / delete 四个。**不做 run_now**：它会在一次工具
  调用里派生一整次 Agent 运行（递归、计费、审批全都在里面），属于人该点的按钮，
  不是模型该顺手触发的动作。
- 作用域硬编码：**只能看和改自己 Agent 的任务**。模型手里有 agent_id 参数
  就等于有了越权删除别人任务的能力，这里不给它这个参数。
- 写操作不默认放行（`DEFAULT_ALLOWED_TOOLS` 里只有 list）：定时任务会持续
  产生运行成本，要由管理员显式放行。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import CronJob, ToolDefinition
from app.services.audit.service import agent_actor
from app.services.scheduling import jobs as cron_jobs

logger = logging.getLogger(__name__)

CRON_LIST_TOOL = "cronjob.list"
CRON_CREATE_TOOL = "cronjob.create"
CRON_UPDATE_TOOL = "cronjob.update"
CRON_DELETE_TOOL = "cronjob.delete"
CRON_TOOL_NAMES = frozenset(
    {CRON_LIST_TOOL, CRON_CREATE_TOOL, CRON_UPDATE_TOOL, CRON_DELETE_TOOL}
)

_JOB_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 64}


def _job_for_agent(db: Session, job_id: str, agent_id: str) -> CronJob:
    """只允许操作自己的任务；别人的任务按「不存在」处理，不泄露存在性。"""
    job = db.get(CronJob, job_id) if job_id else None
    if job is None or job.agent_id != agent_id:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "定时任务不存在",
            status_code=404,
            details={"id": job_id},
        )
    return job


def run_cron_tool(
    db: Session,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    agent_id: str,
    conversation_id: str | None,
) -> dict[str, Any]:
    if not agent_id:
        raise AppError(ErrorCode.POLICY_DENIED, "定时任务工具必须由 Agent 调用", status_code=403)

    if tool_name == CRON_LIST_TOOL:
        limit = max(1, min(int(arguments.get("limit") or 20), 50))
        items, total = cron_jobs.list_jobs(db, agent_id=agent_id, limit=limit, offset=0)
        return {
            "jobs": [cron_jobs.job_summary(job) for job in items],
            "count": len(items),
            "total": total,
            "hint": (
                "schedule 是 UTC 的 5 段 cron（分 时 日 月 周）。"
                "改任务用 cronjob.update；不要再建一条重复的任务。"
            ),
        }

    if tool_name == CRON_CREATE_TOOL:
        job = cron_jobs.create_job(
            db,
            agent_id=agent_id,
            name=str(arguments.get("name") or "scheduled job"),
            prompt=str(arguments.get("prompt") or ""),
            schedule=str(arguments.get("schedule") or ""),
            conversation_id=conversation_id,
            enabled=bool(arguments.get("enabled", True)),
            actor=agent_actor(agent_id),
        )
        return {
            "job": cron_jobs.job_summary(job),
            "hint": "任务已创建。时间按 UTC 解释；向用户复述时请换成他的本地时间。",
        }

    if tool_name == CRON_UPDATE_TOOL:
        job = _job_for_agent(db, str(arguments.get("job_id") or ""), agent_id)
        updated = cron_jobs.update_job(
            db,
            job,
            name=arguments.get("name"),
            prompt=arguments.get("prompt"),
            schedule=arguments.get("schedule"),
            enabled=arguments.get("enabled"),
            actor=agent_actor(agent_id),
        )
        return {"job": cron_jobs.job_summary(updated), "hint": "已更新；下次执行时间随之重算。"}

    if tool_name == CRON_DELETE_TOOL:
        job_id = str(arguments.get("job_id") or "")
        job = _job_for_agent(db, job_id, agent_id)
        cron_jobs.delete_job(db, job, actor=agent_actor(agent_id))
        return {"deleted": job_id, "hint": "任务已删除；提醒用户这会影响后续的自动运行。"}

    raise AppError(ErrorCode.TOOL_NOT_FOUND, f"未知定时任务工具：{tool_name}", status_code=404)


_DEFINITIONS: tuple[tuple[str, str, dict[str, Any], bool], ...] = (
    (
        CRON_LIST_TOOL,
        "列出这个 Agent 的定时任务（名称、cron、是否启用、下次执行时间、最近结果）。",
        {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}},
            "additionalProperties": False,
        },
        True,
    ),
    (
        CRON_CREATE_TOOL,
        "给这个 Agent 创建一个定时任务：按 cron 表达式周期性执行一段提示词。"
        "schedule 是 UTC 的 5 段 cron（如 0 9 * * *）。",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "maxLength": 120, "default": "scheduled job"},
                "prompt": {"type": "string", "minLength": 1, "maxLength": 30000},
                "schedule": {"type": "string", "minLength": 1, "maxLength": 120},
                "enabled": {"type": "boolean", "default": True},
            },
            "required": ["prompt", "schedule"],
            "additionalProperties": False,
        },
        False,
    ),
    (
        CRON_UPDATE_TOOL,
        "修改这个 Agent 的一条定时任务（名称 / 提示词 / cron / 是否启用）。",
        {
            "type": "object",
            "properties": {
                "job_id": _JOB_ID_SCHEMA,
                "name": {"type": "string", "maxLength": 120},
                "prompt": {"type": "string", "minLength": 1, "maxLength": 30000},
                "schedule": {"type": "string", "minLength": 1, "maxLength": 120},
                "enabled": {"type": "boolean"},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
        False,
    ),
    (
        CRON_DELETE_TOOL,
        "删除这个 Agent 的一条定时任务。",
        {
            "type": "object",
            "properties": {"job_id": _JOB_ID_SCHEMA},
            "required": ["job_id"],
            "additionalProperties": False,
        },
        False,
    ),
)


def ensure_cron_tools(db: Session) -> list[str]:
    registered: list[str] = []
    for name, description, schema, read_only in _DEFINITIONS:
        if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == name)):
            continue
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=schema,
                execution_type="builtin",
                enabled=True,
                read_only=read_only,
                timeout_seconds=15.0,
            )
        )
        registered.append(name)
    if registered:
        db.flush()
        logger.info("已注册定时任务工具", extra={"fields": {"tools": sorted(registered)}})
    return registered
