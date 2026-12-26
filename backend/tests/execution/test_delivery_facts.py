"""交付事实：visually_reviewed 由事件推导，而不是模型自述。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.db.session import SessionLocal
from app.models.entities import RunEvent
from app.services.execution import delivery_facts as facts_module
from app.services.execution.delivery_facts import delivery_facts, document_changes


def _run_events(run_id: str, events: list[tuple[str, dict]]) -> None:
    with SessionLocal() as db:
        for seq, (event_type, payload) in enumerate(events, start=1):
            db.add(RunEvent(run_id=run_id, seq=seq, type=event_type, payload=payload))
        db.commit()


def test_visually_reviewed_requires_an_attached_image_event():
    _run_events(
        "run-facts-attached",
        [("workspace.image.attached", {"count": 2, "paths": ["/workspace/output/render-1.png"]})],
    )
    with SessionLocal() as db:
        facts = delivery_facts(db, "run-facts-attached")
    assert facts["visually_reviewed"] is True
    assert facts["images_attached"] == 2
    assert facts["images_skipped"] == 0


def test_skipped_images_are_reported_honestly():
    _run_events(
        "run-facts-skipped",
        [("workspace.image.skipped", {"count": 3, "reason": "vision_unavailable"})],
    )
    with SessionLocal() as db:
        facts = delivery_facts(db, "run-facts-skipped")
    assert facts["visually_reviewed"] is False
    assert facts["images_attached"] == 0
    assert facts["images_skipped"] == 3
    assert facts["skip_reasons"] == ["vision_unavailable"]


def test_document_changes_compare_successive_docx_versions(tmp_path, monkeypatch):
    docx = pytest.importorskip("docx", reason="python-docx 只在可选依赖里")
    before = tmp_path / "before.docx"
    after = tmp_path / "after.docx"
    for path, paragraph in ((before, "旧内容"), (after, "新内容")):
        document = docx.Document()
        document.add_heading("第一章", level=1)
        document.add_paragraph(paragraph)
        document.save(path)
    previous = SimpleNamespace(path="report.docx", sha256="old", id="old-id")
    current = SimpleNamespace(path="report.docx", sha256="new", id="new-id")
    monkeypatch.setattr(
        facts_module,
        "stored_path",
        lambda artifact: before if artifact is previous else after,
    )

    changes = document_changes([previous, current])

    assert changes == [
        {
            "path": "report.docx",
            "from_artifact_id": "old-id",
            "to_artifact_id": "new-id",
            "sections": [
                {
                    "section": "第一章",
                    "change": "changed",
                    "added": 1,
                    "removed": 1,
                    "added_tables": 0,
                    "removed_tables": 0,
                    "summary": "删除 1 段，新增 1 段",
                }
            ],
        }
    ]
