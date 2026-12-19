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
        assert item["prompt"]
        assert item["budget"].keys() == {"searches", "images", "video_seconds"}
