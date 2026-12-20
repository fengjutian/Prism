"""Task-level budget enforcement per conversation."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import TaskBudget
from app.services.task_templates import TASK_TEMPLATES

_SEARCH_TOOL = "web_search"
_IMAGE_TOOL = "media.generate_image"
_SLIDESHOW_TOOL = "video.slideshow"
_VIDEO_TOOL = "media.generate_video"
VIDEO_JOB_RESERVED_SECONDS = 5


def _template_budget(template_id: str) -> tuple[dict[str, int], str] | None:
    for template in TASK_TEMPLATES:
        if template["id"] == template_id:
            budget = template.get("budget") or {}
            return (
                {
                    "searches": int(budget.get("searches", 0)),
                    "images": int(budget.get("images", 0)),
                    "video_seconds": int(budget.get("video_seconds", 0)),
                },
                str(template["title"]),
            )
    return None


def ensure_task_budget(db: Session, conversation_id: str, template_id: str | None) -> TaskBudget | None:
    if not template_id:
        return None
    found = _template_budget(template_id)
    if found is None:
        return None
    limits, _title = found
    existing = db.scalar(select(TaskBudget).where(TaskBudget.conversation_id == conversation_id))
    if existing is not None:
        return existing
    budget = TaskBudget(
        conversation_id=conversation_id,
        template_id=template_id,
        max_searches=limits["searches"],
        max_images=limits["images"],
        max_video_seconds=limits["video_seconds"],
    )
    db.add(budget)
    db.flush()
    return budget


def tool_cost(tool_name: str, arguments: dict[str, Any]) -> tuple[int, int, int]:
    """Return (searches, images, video_seconds) for a governed tool call."""
    if tool_name == _SEARCH_TOOL:
        return 1, 0, 0
    if tool_name == _IMAGE_TOOL:
        return 0, 1, 0
    if tool_name == _SLIDESHOW_TOOL:
        seconds = arguments.get("seconds_per_image", 5)
        images = arguments.get("image_ids")
        pages = len(images) if isinstance(images, list) and images else 1
        try:
            duration = math.ceil(float(seconds) * pages)
        except (TypeError, ValueError):
            duration = 1
        return 0, 0, max(1, duration)
    if tool_name == _VIDEO_TOOL:
        # provider 的真实时长在异步完成后才确定；提交时按保守值预扣。
        return 0, 0, VIDEO_JOB_RESERVED_SECONDS
    return 0, 0, 0


def charge_task_budget(
    db: Session,
    conversation_id: str | None,
    *,
    tool_name: str,
    arguments: dict[str, Any],
) -> TaskBudget | None:
    if not conversation_id:
        return None
    searches, images, video_seconds = tool_cost(tool_name, arguments)
    if not (searches or images or video_seconds):
        return None
    budget = db.scalar(select(TaskBudget).where(TaskBudget.conversation_id == conversation_id))
    if budget is None:
        return None
    checks = [
        (searches, budget.max_searches, budget.used_searches, "搜索次数"),
        (images, budget.max_images, budget.used_images, "出图张数"),
        (video_seconds, budget.max_video_seconds, budget.used_video_seconds, "视频时长"),
    ]
    for cost, limit, used, label in checks:
        if cost and limit >= 0 and used + cost > limit:
            raise AppError(
                ErrorCode.QUOTA_EXCEEDED,
                f"任务预算不足：{label}已用 {used}/{limit}，本次需要 {cost}",
                status_code=429,
            )
    budget.used_searches += searches
    budget.used_images += images
    budget.used_video_seconds += video_seconds
    db.flush()
    return budget


def settle_video_task_budget(
    db: Session, conversation_id: str | None, actual_seconds: float | None
) -> TaskBudget | None:
    """按 provider 回报的真实时长结算异步视频任务（修正提交时的保守预扣）。"""
    if not conversation_id or actual_seconds is None:
        return None
    budget = db.scalar(select(TaskBudget).where(TaskBudget.conversation_id == conversation_id))
    if budget is None:
        return None
    actual = max(0, math.ceil(actual_seconds))
    budget.used_video_seconds = max(
        0, budget.used_video_seconds - VIDEO_JOB_RESERVED_SECONDS + actual
    )
    db.flush()
    return budget
