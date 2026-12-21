from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.base import now_utc
from app.models.workflow import WorkflowCancellationRequest, WorkflowExecution, WorkflowOutboxEvent
from app.workflows import graph


def _definition(client, spec: dict) -> dict:
    response = client.post(
        "/api/v1/workflow-definitions",
        json={"name": spec["name"], "spec": spec, "enabled": True},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _run(client, workflow_id: str) -> dict:
    response = client.post(f"/api/v1/workflow-definitions/{workflow_id}/runs", json={"input": {}})
    assert response.status_code == 202, response.text
    return response.json()


def test_outbox_dead_letters_and_can_be_filtered_and_replayed(client, monkeypatch):
    workflow = _definition(
        client,
        {"name": "outbox-dead-letter", "nodes": [{"id": "work", "kind": "noop"}], "edges": []},
    )
    execution = _run(client, workflow["id"])

    with SessionLocal() as session:
        event = session.scalar(
            select(WorkflowOutboxEvent).where(WorkflowOutboxEvent.execution_id == execution["id"])
        )
        assert event is not None
        event.status = "pending"
        event.available_at = now_utc()
        session.commit()
        event_id = event.id

    monkeypatch.setattr(settings, "workflow_outbox_max_attempts", 1)
    monkeypatch.setattr(
        graph,
        "_publish_workflow_outbox_event",
        lambda _event: (_ for _ in ()).throw(RuntimeError("publisher unavailable")),
    )
    graph.drain_workflow_outbox()

    response = client.get("/api/v1/workflow-outbox-events", params={"status": "dead_letter"})
    assert response.status_code == 200, response.text
    assert any(item["id"] == event_id for item in response.json()["items"])

    replay = client.post(f"/api/v1/workflow-outbox-events/{event_id}/replay")
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "pending"
    assert replay.json()["attempts"] == 0


def test_cancellation_request_is_idempotent_and_cancels_waiting_node(client):
    workflow = _definition(
        client,
        {
            "name": "cancel-delay",
            "nodes": [{"id": "wait", "kind": "delay", "seconds": 3600}],
            "edges": [],
        },
    )
    execution = _run(client, workflow["id"])
    body = {"idempotency_key": f"cancel-{execution['id']}", "reason": "operator request"}

    first = client.post(f"/api/v1/workflow-executions/{execution['id']}/nodes/wait/cancel", json=body)
    second = client.post(f"/api/v1/workflow-executions/{execution['id']}/nodes/wait/cancel", json=body)

    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["status"] == "cancelled"
    status_response = client.get(f"/api/v1/workflow-cancellations/{first.json()['id']}")
    assert status_response.status_code == 200
    assert status_response.json()["external_job_id"].endswith(":wait")
    lookup = client.get(
        "/api/v1/workflow-cancellations",
        params={"external_job_id": status_response.json()["external_job_id"]},
    )
    assert lookup.status_code == 200
    assert lookup.json()["items"][0]["id"] == first.json()["id"]


def test_uncancellable_side_effect_node_rejects_cancellation(client):
    workflow = _definition(
        client,
        {
            "name": "uncancellable-script",
            "nodes": [{"id": "effect", "kind": "script", "code": "print('{}')"}],
            "edges": [],
        },
    )
    execution = _run(client, workflow["id"])
    response = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/nodes/effect/cancel",
        json={"idempotency_key": f"reject-{execution['id']}"},
    )
    assert response.status_code == 409


def test_expired_cancellation_fences_worker(client):
    workflow = _definition(
        client,
        {"name": "cancel-timeout", "nodes": [{"id": "work", "kind": "noop"}], "edges": []},
    )
    execution = _run(client, workflow["id"])
    with SessionLocal() as session:
        execution_row = session.get(WorkflowExecution, execution["id"])
        assert execution_row is not None
        request = WorkflowCancellationRequest(
            tenant_id=execution_row.tenant_id,
            execution_id=execution["id"],
            node_id="work",
            idempotency_key=f"expired-{execution['id']}",
            status="cancel_requested",
            attempts=1,
            deadline_at=now_utc() - timedelta(seconds=1),
        )
        session.add(request)
        session.commit()
        request_id = request.id

    assert graph.expire_cancellation_requests() >= 1
    with SessionLocal() as session:
        request = session.get(WorkflowCancellationRequest, request_id)
        assert request is not None
        assert request.status == "cancel_failed"
