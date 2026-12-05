"""M3：手工资料的只读状态与显式语义对账。"""


def _put_policy(client, agent_id: str, **payload) -> None:
    response = client.put(f"/api/v1/agents/{agent_id}/memory-policy", json=payload)
    assert response.status_code == 200, response.text


def test_review_status_without_documents(client, agent):
    response = client.get(f"/api/v1/agents/{agent['id']}/memory-policy/review-status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict)
    assert body.get("status") in {
        "not_checked",
        "partial",
        "complete",
        "uncertain",
        "unavailable",
        "disabled",
    }


def test_reconcile_requires_documents(client, agent):
    response = client.post(f"/api/v1/agents/{agent['id']}/memory-policy/reconcile")
    assert response.status_code == 422


def test_reconcile_degrades_without_usable_model(client, agent):
    _put_policy(client, agent["id"], profile="用户偏好深色主题", instructions="回答尽量短")
    response = client.post(f"/api/v1/agents/{agent['id']}/memory-policy/reconcile")
    # mock provider 给不出对账 JSON：要么成功返回状态，要么明确 502，不能 500
    assert response.status_code in {200, 502}
    if response.status_code == 200:
        assert isinstance(response.json(), dict)


def test_reconcile_is_audited(client, agent):
    _put_policy(client, agent["id"], profile="用户偏好深色主题")
    client.post(f"/api/v1/agents/{agent['id']}/memory-policy/reconcile")
    logs = client.get("/api/v1/audit-logs", params={"action": "memory.policy.reconcile"}).json()
    assert logs["total"] == 1
