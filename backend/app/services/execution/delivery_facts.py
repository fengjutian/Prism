"""运行交付事实：由平台事件推导，而不是听模型自述。"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import RunEvent, ToolArtifact
from app.services.artifacts.document_diff import section_diff
from app.services.artifacts.service import stored_path

logger = logging.getLogger(__name__)

_VISUAL_ATTACHED = "workspace.image.attached"
_VISUAL_SKIPPED = "workspace.image.skipped"


def document_changes(artifacts: list[ToolArtifact]) -> list[dict[str, Any]]:
    """为同一路径下连续的 .docx 版本生成章节级变更说明（artifact 需按时间升序）。"""
    versions: dict[str, list[ToolArtifact]] = {}
    for artifact in artifacts:
        if artifact.path.lower().endswith(".docx"):
            versions.setdefault(artifact.path, []).append(artifact)

    changes: list[dict[str, Any]] = []
    for path, items in versions.items():
        if len(items) < 2:
            continue
        previous, current = items[-2], items[-1]
        if previous.sha256 == current.sha256:
            continue
        before, after = stored_path(previous), stored_path(current)
        if before is None or after is None:
            continue
        try:
            sections = section_diff(before.read_bytes(), after.read_bytes())
        except Exception:
            logger.warning("无法生成文档章节变更摘要", exc_info=True, extra={"fields": {"path": path}})
            continue
        if sections:
            changes.append(
                {
                    "path": path,
                    "from_artifact_id": previous.id,
                    "to_artifact_id": current.id,
                    "sections": sections,
                }
            )
    return changes


def delivery_facts(db: Session, run_id: str) -> dict[str, Any]:
    """汇总一次运行的视觉核对证据、产物列表与文档章节变更。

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
        "document_changes": document_changes(list(artifacts)),
    }
