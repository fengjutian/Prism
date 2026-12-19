"""交付事实：visually_reviewed 由事件推导，而不是模型自述。"""

from __future__ import annotations

from app.db.session import SessionLocal
from app.models.entities import RunEvent
from app.services.execution.delivery_facts import delivery_facts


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
