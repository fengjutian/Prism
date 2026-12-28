from app.db.session import SessionLocal
from app.models.entities import ExpertPerformanceEvent
from app.services.agents.collaboration.expert_intelligence import record_performance


def _record(agent_id: str, run_id: str, *, accepted: bool, score: int, retried: bool = False):
    with SessionLocal() as db:
        record_performance(
            db,
            agent_id=agent_id,
            reviewer_agent_id=None,
            run_id=run_id,
            task_risk="medium",
            quality={"score": score, "accepted": accepted},
            retry_count=1 if retried else 0,
            reviewed=False,
            metrics={"expert_runs": 2 if retried else 1, "duration_ms": 120},
            failures=[] if accepted else [{"code": "incomplete_output"}],
        )
        db.commit()


def test_scorecards_and_recommendations_rank_real_events(client, agent):
    better = client.post("/api/v1/agents", json={"name": "高分专家", "model": "gpt-4o-mini"}).json()
    _record(better["id"], "run_intelligence_good_1", accepted=True, score=95)
    _record(better["id"], "run_intelligence_good_2", accepted=True, score=90)
    _record(agent["id"], "run_intelligence_bad_1", accepted=False, score=30, retried=True)

    cards_response = client.get("/api/v1/expert-intelligence/scorecards")
    assert cards_response.status_code == 200, cards_response.text
    cards = cards_response.json()
    assert cards[0]["agent_id"] == better["id"]
    assert cards[0]["samples"] == 2
    assert cards[0]["accepted_rate"] == 1.0

    recommendation = client.get("/api/v1/expert-intelligence/recommendations", params={"limit": 1})
    assert recommendation.status_code == 200
    assert recommendation.json()[0]["agent_id"] == better["id"]


def test_event_feed_filters_failures(client, agent):
    _record(agent["id"], "run_intelligence_filter_1", accepted=False, score=20)

    response = client.get(
        "/api/v1/expert-intelligence/events",
        params={"agent_id": agent["id"], "accepted": False},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] >= 1
    assert all(item["agent_id"] == agent["id"] and not item["accepted"] for item in body["items"])
    assert any(item["failure_codes"] == ["incomplete_output"] for item in body["items"])


def test_performance_run_id_is_idempotent(agent):
    _record(agent["id"], "run_intelligence_idempotent", accepted=True, score=88)
    _record(agent["id"], "run_intelligence_idempotent", accepted=False, score=1)

    with SessionLocal() as db:
        rows = db.query(ExpertPerformanceEvent).filter_by(run_id="run_intelligence_idempotent").all()
        assert len(rows) == 1
        assert rows[0].quality_score == 88
