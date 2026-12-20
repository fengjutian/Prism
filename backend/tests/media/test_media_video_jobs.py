"""Async video provider contract and job worker."""

from __future__ import annotations

import base64

import httpx

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.media import video_provider
from app.services.media.video_jobs import create_job, tick_media_jobs


def _configure(monkeypatch) -> None:
    monkeypatch.setattr(settings, "media_video_base_url", "https://video.example/v1")
    monkeypatch.setattr(settings, "media_video_api_key", "sk-video-secret")
    monkeypatch.setattr(settings, "media_video_model", "test-video-model")


def test_video_provider_submits_and_polls_base64(monkeypatch):
    _configure(monkeypatch)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.method == "POST":
            return httpx.Response(200, json={"id": "vp-1"})
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "b64_json": base64.b64encode(b"mp4-body").decode(),
                "duration": 8,
            },
        )

    transport = httpx.MockTransport(handler)
    job_id = video_provider.submit_video("a dog runs", transport=transport)
    assert job_id == "vp-1"
    result = video_provider.poll_video("vp-1", transport=transport)
    assert result["status"] == "succeeded"
    assert result["video"] == b"mp4-body"
    assert result["duration_seconds"] == 8.0
    assert calls == ["POST /v1/videos/generations", "GET /v1/videos/generations/vp-1"]


def test_video_job_worker_submits_polls_and_persists_artifact(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(video_provider, "submit_video", lambda prompt, model=None, transport=None: "vp-2")
    monkeypatch.setattr(
        video_provider,
        "poll_video",
        lambda provider_job_id, transport=None: {
            "status": "succeeded",
            "video": b"video-bytes",
            "error": "",
            "duration_seconds": 12.0,
        },
    )
    from app.services.governance.task_budget import charge_task_budget, ensure_task_budget

    with SessionLocal() as db:
        budget = ensure_task_budget(db, "conv-video-budget", "visual-and-video")
        assert budget is not None
        charge_task_budget(db, "conv-video-budget", tool_name="media.generate_video", arguments={})
        job = create_job(
            db,
            prompt="a dog runs",
            model="test-video-model",
            run_id="run-media",
            agent_id=None,
            conversation_id="conv-video-budget",
            invocation_id="inv-media",
            sensitivity_level="L1",
        )
        job_id = job.id
        db.commit()

        tick_media_jobs(db)
        db.refresh(job)
        db.refresh(budget)
        assert job.status == "succeeded"
        assert job.artifact_id
        assert job.result["artifact_id"] == job.artifact_id
        assert job.result["size"] == len(b"video-bytes")
        assert job.result["duration_seconds"] == 12.0
        assert budget.used_video_seconds == 12

    # 状态查询走同一个表，不需要 provider。
    with SessionLocal() as db:
        from app.services.tooling.builtin.media_video import run_media_video_status

        status = run_media_video_status(db, {"job_id": job_id})
        assert status["status"] == "succeeded"
        assert status["artifact_id"]


def test_media_job_status_api(client):
    with SessionLocal() as db:
        job = create_job(
            db,
            prompt="status api",
            model="test-video-model",
            run_id="run-api",
            agent_id=None,
            conversation_id=None,
            invocation_id="inv-api",
            sensitivity_level="L1",
        )
        job_id = job.id
        db.commit()

    response = client.get(f"/api/v1/media/jobs/{job_id}")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued"

