"""运行交付事实：由平台事件推导，而不是听模型自述。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import RunEvent, ToolArtifact

_VISUAL_ATTACHED = "workspace.image.attached"
_VISUAL_SKIPPED = "workspace.image.skipped"


def delivery_facts(db: Session, run_id: str) -> dict[str, Any]:
    """汇总一次运行的视觉核对证据与产物列表。

    `visually_reviewed` 只有在真的发生过 `workspace.image.attached`（图片回灌给
    视觉模型）时才为 true；`workspace.image.skipped` 说明模型没看到图，必须如实
    返回 false 并带上原因。
    """
    events = db.execute(
        select(RunEvent.type, RunEvent.payload).where(
            RunEvent.run_id == run_id,
            RunEvent.type.in_((_VISUAL_ATTACHED, _VISUAL_SKIPPED)),
        )
    ).all()
    attached = 0
    skipped = 0
    skip_reasons: set[str] = set()
    for event_type, payload in events:
        data = payload or {}
        count = int(data.get("count") or 0)
        if event_type == _VISUAL_ATTACHED:
            attached += max(0, count)
        else:
            skipped += max(0, count)
            reason = str(data.get("reason") or "").strip()
            if reason:
                skip_reasons.add(reason)
    artifacts = db.scalars(
        select(ToolArtifact)
        .where(ToolArtifact.run_id == run_id)
        .order_by(ToolArtifact.created_at, ToolArtifact.id)
    ).all()
    return {
        "run_id": run_id,
        "visually_reviewed": attached > 0,
        "images_attached": attached,
        "images_skipped": skipped,
        "skip_reasons": sorted(skip_reasons),
        "artifacts": [
            {"id": item.id, "path": item.path, "tool_name": item.tool_name, "sha256": item.sha256}
            for item in artifacts
        ],
    }
