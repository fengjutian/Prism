"""M2：提炼候选的列举与裁决（前端候选页的后端）。"""

from prism_memory.types import Candidate

from app.services.memory_store.library import open_memory


def _seed(agent_id: str, candidate_id: str = "cand-1") -> None:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    with open_memory("default", agent_id) as memory:
        event = memory.add_raw(
            "项目统一使用深色主题",
            event_type="user_message",
            session_id="conv-1",
            timestamp=now,
        )
        memory.add_candidate(
            Candidate(
                id=candidate_id,
                raw_event_ids=[event.id],
                candidate_type="Fact",
                status="pending",
                title="项目主题",
                assertion="项目统一使用深色主题",
                verbatim_quote="项目统一使用深色主题",
                quote_event_id=event.id,
                subject_name="项目",
                subject_entity_type="Project",
                target_entity_id=None,
                confidence="high",
                importance="medium",
                recommended_action="promote",
                promotion_reason="",
                extractor_version="test",
                created_at=now,
            )
        )


def test_list_candidates_defaults_to_pending(client, agent):
    _seed(agent["id"])
    response = client.get("/api/v1/memories/candidates", params={"agent_id": agent["id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body] == ["cand-1"]
    assert body[0]["assertion"] == "项目统一使用深色主题"
    assert body[0]["quote"] == "项目统一使用深色主题"
    assert body[0]["confidence"] == "high"


def test_promote_candidate_creates_atom(client, agent):
    _seed(agent["id"])
    response = client.post(
        "/api/v1/memories/candidates/cand-1/promote", params={"agent_id": agent["id"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["promoted"] + response.json()["merged"] >= 0

    page = client.get("/api/v1/memories").json()
    assert any("深色主题" in item["content"] for item in page["items"])
    remaining = client.get(
        "/api/v1/memories/candidates", params={"agent_id": agent["id"]}
    ).json()
    assert remaining == []


def test_reject_candidate(client, agent):
    _seed(agent["id"], "cand-2")
    response = client.post(
        "/api/v1/memories/candidates/cand-2/reject", params={"agent_id": agent["id"]}
    )
    assert response.status_code == 200
    assert client.get(
        "/api/v1/memories/candidates", params={"agent_id": agent["id"]}
    ).json() == []


def test_unknown_candidate_is_404(client, agent):
    response = client.post(
        "/api/v1/memories/candidates/missing/promote", params={"agent_id": agent["id"]}
    )
    assert response.status_code == 404


def test_candidates_require_agent(client):
    assert client.get("/api/v1/memories/candidates").status_code == 422


def test_review_queue_merges_candidates_and_recall(client, agent):
    _seed(agent["id"], "cand-q")
    client.post(
        "/api/v1/memories",
        json={
            "content": "项目统一使用深色主题（旧结论）",
            "agent_id": agent["id"],
            "source_conversation_id": "conv-q",
        },
    )
    client.put(
        f"/api/v1/agents/{agent['id']}/memory-policy",
        json={"profile": "项目统一使用深色主题"},
    )

    body = client.get(f"/api/v1/agents/{agent['id']}/memory-review").json()
    kinds = {item["kind"] for item in body["items"]}
    assert "candidate" in kinds
    assert "recall" in kinds
    candidate = next(item for item in body["items"] if item["kind"] == "candidate")
    assert candidate["actions"] == ["promote", "reject"]
    recall = next(item for item in body["items"] if item["kind"] == "recall")
    assert recall["actions"] == ["keep", "suppress"]
