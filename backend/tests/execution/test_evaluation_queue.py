import asyncio
import json
from datetime import timedelta

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.evals.alerts import deliver_one
from app.evals.queue import dispatch_due, process_job, tick
from app.models.entities import ApiKey, EvaluationJob, now_utc

ROOT = "/api/v1/evaluations"


def test_alert_delivery_and_mute(client, agent, monkeypatch, tenant_key, make_key):
    suite = publish(client)
    path = f"{ROOT}/alerts/{suite}/{agent['id']}"
    assert not client.get(path).json()["enabled"]
    config = {"enabled": True, "webhook": True, "threshold": 90}
    monkeypatch.setenv("PRISM_EVAL_WEBHOOKS", '{"default":"http://example.test"}')
    assert client.put(path, json=config).status_code == 409
    monkeypatch.setenv("PRISM_EVAL_WEBHOOKS", '{"default":"https://example.test/secret"}')
    assert client.put(path, json=config).status_code == 200
    sent = []

    async def receive(self, request, **kwargs):
        sent.append(json.loads(request.content))
        return httpx.Response(204, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", receive)
    for silence in ("keep", "hour", "resume"):
        assert client.put(path, json={**config, "silence": silence}).status_code == 200
        job = client.post(ROOT + "/jobs", json={"suite_id": suite, "agent_id": agent["id"], "threshold": 50})
        asyncio.run(tick())
        assert client.get(ROOT + "/jobs/" + job.json()["id"]).json()["gate"]
        asyncio.run(deliver_one())
        asyncio.run(deliver_one())
        history = client.get(path).json()
        assert history["events"][0]["delivery"] == ("muted" if silence == "hour" else "sent")
        assert "secret" not in str(history)
    assert len(sent) == 2
    assert set(sent[0]) == {"suite_id", "agent_id", "job_id", "passed", "total", "reason", "threshold"}
    client.headers["Authorization"] = "Bearer " + make_key("viewer")
    assert client.put(path, json=config).status_code == 403
    client.headers["Authorization"] = "Bearer " + tenant_key("isolated")
    assert client.get(path).status_code == 404


def test_alert_timeout(client, agent):
    suite = publish(client)
    path = f"{ROOT}/alerts/{suite}/{agent['id']}"
    assert client.put(path, json={"enabled": True, "webhook": False, "threshold": 1}).status_code == 200
    job = client.post(ROOT + "/jobs", json={"suite_id": suite, "agent_id": agent["id"]}).json()
    with SessionLocal() as db:
        record = db.get(EvaluationJob, job["id"])
        record.status = "running"
        record.updated_at = now_utc() - timedelta(hours=1)
        db.commit()
    asyncio.run(tick())
    event = client.get(path).json()["events"][0]
    assert event["reason"] == "timeout" and event["delivery"] == "local"


SUITE = {
    "name": "shared",
    "cases": [
        {"name": "ok", "prompt": "hello", "expect": {"run_status": "succeeded"}},
        {"name": "miss", "prompt": "hello", "expect": {"contains": ["unlikely-regression-string-324"]}},
    ],
}


def publish(client):
    response = client.post(ROOT + "/suites", json=SUITE)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def enqueue(client, agent, **options):
    response = client.post(ROOT + "/jobs", json={"suite_id": publish(client), "agent_id": agent["id"], **options})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_gate_and_no_duplicate_delivery(client, agent):
    job_id = enqueue(client, agent, threshold=50)
    asyncio.run(tick())
    data = client.get(ROOT + "/jobs/" + job_id).json()
    assert data["status"] == "passed", data
    assert data["gate"] and len(data["results"]) == 2
    assert all("model" in result for result in data["results"])
    assert data["results"][1]["failures"] == ["contains"]
    asyncio.run(process_job(job_id, "default"))
    assert client.get(ROOT + "/jobs/" + job_id).json() == data
    second = enqueue(client, agent)
    asyncio.run(tick())
    assert client.get(ROOT + "/jobs/" + second).json()["status"] == "failed"


def test_scoping_and_validation(client, tenant_key, make_key):
    suite = publish(client)
    assert client.post(ROOT + "/suites", json={**SUITE, "tools": ["write"]}).status_code == 422
    client.headers["Authorization"] = "Bearer " + make_key("viewer")
    assert client.get(ROOT + "/suites").status_code == 403
    client.headers["Authorization"] = "Bearer " + tenant_key("other")
    assert client.get(ROOT + "/suites").json() == []
    assert client.get(ROOT + "/suites/" + suite).status_code == 404


def test_cancel_and_revoke(client, agent):
    job_id = enqueue(client, agent)
    assert client.post(f"{ROOT}/jobs/{job_id}/cancel").json()["status"] == "cancelled"
    job_id = enqueue(client, agent)
    with SessionLocal() as db:
        job = db.get(EvaluationJob, job_id)
        db.get(ApiKey, job.key_id).enabled = False
        db.commit()
    asyncio.run(tick())
    with SessionLocal() as db:
        job = db.get(EvaluationJob, job_id)
        assert job.status == "failed" and job.results[0]["failures"] == ["execution"]


def test_cron_does_not_overlap(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "cron_enabled", True)
    plan = enqueue(client, agent, schedule="* * * * *")
    now = now_utc() + timedelta(minutes=2)
    dispatch_due(now)
    dispatch_due(now + timedelta(minutes=2))
    with SessionLocal() as db:
        children = db.scalars(select(EvaluationJob).where(EvaluationJob.plan_id == plan)).all()
        assert len(children) == 1
    assert client.post(f"{ROOT}/jobs/{plan}/cancel").json()["status"] == "cancelled"
