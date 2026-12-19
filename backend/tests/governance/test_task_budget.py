"""Task-level budgets are created from task templates and charged per tool call."""

from __future__ import annotations

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.services.governance.task_budget import charge_task_budget, tool_cost


def test_conversation_template_creates_budget_and_charges(client, agent):
    response = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={"title": "视觉任务", "task_template_id": "visual-and-video"},
    )
    assert response.status_code == 201, response.text
    conversation_id = response.json()["id"]

    with SessionLocal() as db:
        for _ in range(4):
            charged = charge_task_budget(
                db,
                conversation_id,
                tool_name="media.generate_image",
                arguments={},
            )
            assert charged is not None
        with pytest.raises(AppError) as excinfo:
            charge_task_budget(
                db,
                conversation_id,
                tool_name="media.generate_image",
                arguments={},
            )
        assert excinfo.value.status_code == 429
        db.rollback()


def test_slideshow_cost_uses_pages_and_seconds():
    assert tool_cost("web_search", {}) == (1, 0, 0)
    assert tool_cost("video.slideshow", {"image_ids": ["a", "b"], "seconds_per_image": 2}) == (0, 0, 4)
    assert tool_cost("video.slideshow", {"pptx_id": "deck", "seconds_per_image": 3}) == (0, 0, 3)
