"""Task entry templates API."""

from __future__ import annotations


def test_task_templates_cover_the_four_enterprise_tasks(client):
    response = client.get("/api/v1/task-templates")
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert {item["id"] for item in items} == {
        "write-document",
        "make-deck",
        "visual-and-video",
        "market-research",
    }
    for item in items:
        assert item["title"]
        steps = item["prompt"].splitlines()
        assert len(steps) == 6
        assert all(step.startswith(f"{index}. ") for index, step in enumerate(steps, 1))
        assert len(item["prompt"]) >= 300
        assert item["budget"].keys() == {"searches", "images", "video_seconds"}
