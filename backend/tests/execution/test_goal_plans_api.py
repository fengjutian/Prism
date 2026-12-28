"""目标计划 API：列表 / 详情 / 跨会话交接。

守的是权限边界与交接语义：

- 计划属于某个会话，**看得到会话才看得到计划**；
- 交接把计划挪到另一个会话，**读得到目标会话才交得过去**；
- 交接包必须带上「已确认的成果」，新会话据此不重复写入。
"""

from __future__ import annotations

from app.db.session import SessionLocal
from app.models.entities import Run
from app.services.agents.planning import goal_plan, goal_plans


def _seed_plan(conversation_id: str, goal: str = "把报表做完") -> str:
    plan = goal_plan.new_plan(goal)
    plan["stages"] = goal_plan.parse_stages(
        [
            {"title": "取数", "criteria": ["数据取到了"], "depends_on": []},
            {"title": "出图", "criteria": ["图出来了"], "depends_on": [0]},
        ]
    )
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED, evidence=["数据取到了"])
    with SessionLocal() as db:
        run = Run(id="run-goal-plan-api", conversation_id=conversation_id, status="running")
        db.add(run)
        db.flush()
        row = goal_plans.record(db, run, plan)
        db.commit()
        return str(row.plan_id)


def _other_conversation(client, agent) -> dict:
    response = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={"title": "接手会话"})
    assert response.status_code == 201
    return response.json()


def test_goal_plans_are_listed_for_the_conversation(client, conversation):
    plan_id = _seed_plan(conversation["id"])

    page = client.get(f"/api/v1/goal-plans?conversation_id={conversation['id']}").json()

    assert page["total"] == 1
    assert page["items"][0]["plan_id"] == plan_id
    assert page["items"][0]["stage_passed"] == 1
    assert page["items"][0]["stage_total"] == 2


def test_goal_plan_detail_carries_the_handoff_package(client, conversation):
    plan_id = _seed_plan(conversation["id"])

    detail = client.get(f"/api/v1/goal-plans/{plan_id}").json()

    assert detail["plan_id"] == plan_id
    assert [item["stage_id"] for item in detail["handoff"]["confirmed"]] == ["s1"]
    assert [item["stage_id"] for item in detail["handoff"]["remaining"]] == ["s2"]
    assert detail["handoff"]["next_stage"]["stage_id"] == "s2"


def test_handoff_moves_the_plan_to_the_target_conversation(client, agent, conversation):
    plan_id = _seed_plan(conversation["id"])
    target = _other_conversation(client, agent)

    response = client.post(f"/api/v1/goal-plans/{plan_id}/handoff", json={"conversation_id": target["id"]})
    assert response.status_code == 200, response.text
    package = response.json()
    assert package["from_conversation_id"] == conversation["id"]
    assert package["to_conversation_id"] == target["id"]
    assert package["handoffs"] == 1

    moved = client.get(f"/api/v1/goal-plans?conversation_id={target['id']}").json()
    assert [item["plan_id"] for item in moved["items"]] == [plan_id]
    left = client.get(f"/api/v1/goal-plans?conversation_id={conversation['id']}").json()
    assert left["total"] == 0


def test_handoff_to_an_unknown_conversation_is_404(client, conversation):
    plan_id = _seed_plan(conversation["id"])

    response = client.post(
        f"/api/v1/goal-plans/{plan_id}/handoff", json={"conversation_id": "conv-does-not-exist"}
    )

    assert response.status_code == 404


def test_viewer_cannot_hand_off_a_plan(client, conversation, make_key):
    plan_id = _seed_plan(conversation["id"])
    headers = {"Authorization": f"Bearer {make_key('viewer')}"}

    response = client.post(
        f"/api/v1/goal-plans/{plan_id}/handoff",
        json={"conversation_id": conversation["id"]},
        headers=headers,
    )

    assert response.status_code == 403


def test_another_tenant_cannot_see_the_plan(client, conversation, tenant_key):
    plan_id = _seed_plan(conversation["id"])
    headers = {"Authorization": f"Bearer {tenant_key('other-tenant')}"}

    assert client.get(f"/api/v1/goal-plans/{plan_id}", headers=headers).status_code == 404
    listing = client.get("/api/v1/goal-plans", headers=headers).json()
    assert listing["total"] == 0
