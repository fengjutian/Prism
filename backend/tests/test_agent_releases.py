"""Agent 发布 / 灰度（V0.4）。

三条不变量：

1. **没有发布时行为不变**：改了 Agent 立即生效（与历史行为一致）；
2. **有发布时以发布为准**：改了 Agent 不发布，线上仍然跑发布快照；
3. **灰度必须粘**：同一个 conversation 永远落在同一条发布上。
"""

from __future__ import annotations

from app.services.agents import agent_releases
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelReply, StreamDone


class _Provider:
    def __init__(self) -> None:
        self.models: list[str] = []

    async def generate(self, *, model, messages, tools=None):
        self.models.append(model)
        return ModelReply(text="ok")

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _use(monkeypatch, provider: _Provider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _send(client, conversation, text: str = "你好"):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": text},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _manual_version(client, agent_id: str) -> dict:
    response = client.post(f"/api/v1/agents/{agent_id}/versions", json={"label": "里程碑"})
    assert response.status_code == 201, response.text
    return response.json()


def _publish(client, agent_id: str, version_id: str, **payload):
    body = {"version_id": version_id, **payload}
    return client.post(f"/api/v1/agents/{agent_id}/releases", json=body)


def _run_release(client, run_id: str) -> str | None:
    # run 详情里不带 release_id，但 event 里带；这里直接用 run 的 model 判断会更绕，
    # 所以从 run.started 事件里读。
    events = client.get(f"/api/v1/runs/{run_id}/events", params={"limit": 50}).json()
    items = events["items"] if isinstance(events, dict) else events
    for event in items:
        if event.get("type") == "run.started":
            return event.get("payload", {}).get("release_id")
    return None


# ---------------------------------------------------------------------------
# 发布生命周期
# ---------------------------------------------------------------------------


def test_first_release_is_stable(client, agent):
    version = _manual_version(client, agent["id"])
    response = _publish(client, agent["id"], version["id"])
    assert response.status_code == 201, response.text

    body = response.json()
    assert body["channel"] == "stable"
    assert body["status"] == "active"
    assert body["version"] == version["version"]

    listed = client.get(f"/api/v1/agents/{agent['id']}/releases").json()
    assert [item["id"] for item in listed] == [body["id"]]


def test_canary_requires_a_stable_release_first(client, agent):
    version = _manual_version(client, agent["id"])
    response = _publish(client, agent["id"], version["id"], channel="canary", traffic_percent=10)
    assert response.status_code == 409
    assert "稳定发布" in response.json()["error"]["message"]


def test_traffic_must_leave_room_for_stable(client, agent):
    version = _manual_version(client, agent["id"])
    _publish(client, agent["id"], version["id"])
    response = _publish(client, agent["id"], version["id"], channel="canary", traffic_percent=100)
    assert response.status_code == 422


def test_publish_unknown_version_is_404(client, agent):
    response = _publish(client, agent["id"], "no-such-version")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 运行时生效
# ---------------------------------------------------------------------------


def test_published_release_overrides_live_agent_config(client, agent, conversation, monkeypatch):
    """发布之后，直接改 Agent 不再影响线上——这是发布这一层存在的全部意义。"""
    provider = _Provider()
    _use(monkeypatch, provider)

    first = _manual_version(client, agent["id"])  # 快照里的 model 是创建时的默认模型
    released = _publish(client, agent["id"], first["id"]).json()
    _send(client, conversation)
    assert provider.models[-1] == released["snapshot"]["model"]

    # 直接改 Agent（不发布）：线上必须还是发布里的模型
    patched = client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "live-only-model"})
    assert patched.status_code == 200
    _send(client, conversation)
    assert provider.models[-1] == released["snapshot"]["model"]


def test_promote_makes_canary_the_full_release(client, agent, conversation, monkeypatch):
    provider = _Provider()
    _use(monkeypatch, provider)

    v1 = _manual_version(client, agent["id"])
    stable = _publish(client, agent["id"], v1["id"]).json()

    # 改配置 → 自动存一版 → 发灰度
    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "canary-model"})
    versions = client.get(f"/api/v1/agents/{agent['id']}/versions").json()
    canary_version = versions[0]
    canary = _publish(
        client, agent["id"], canary_version["id"], channel="canary", traffic_percent=10
    ).json()

    promoted = client.post(
        f"/api/v1/agents/{agent['id']}/releases/{canary['id']}/promote"
    ).json()
    assert promoted["channel"] == "stable"
    assert promoted["traffic_percent"] == 0

    # 旧稳定版被归档
    archived = client.get(
        f"/api/v1/agents/{agent['id']}/releases", params={"include_archived": True}
    ).json()
    statuses = {item["id"]: item["status"] for item in archived}
    assert statuses[stable["id"]] == "archived"
    assert statuses[canary["id"]] == "active"

    _send(client, conversation)
    assert provider.models[-1] == "canary-model"


def test_canary_traffic_is_sticky_per_conversation(client, agent, monkeypatch):
    """分流按 conversation 哈希：同一会话两次请求必须落在同一条发布上。"""
    provider = _Provider()
    _use(monkeypatch, provider)

    v1 = _manual_version(client, agent["id"])
    stable = _publish(client, agent["id"], v1["id"]).json()
    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "canary-model"})
    version = client.get(f"/api/v1/agents/{agent['id']}/versions").json()[0]
    canary = _publish(
        client, agent["id"], version["id"], channel="canary", traffic_percent=50
    ).json()

    in_canary = None
    in_stable = None
    for index in range(20):
        created = client.post(
            f"/api/v1/agents/{agent['id']}/conversations",
            json={"title": f"分流-{index}"},
        ).json()
        if agent_releases.bucket_of(created["id"]) < 50:
            in_canary = created
            break
    for index in range(20):
        created = client.post(
            f"/api/v1/agents/{agent['id']}/conversations",
            json={"title": f"稳定-{index}"},
        ).json()
        if agent_releases.bucket_of(created["id"]) >= 50:
            in_stable = created
            break

    assert in_canary is not None and in_stable is not None

    first = _send(client, in_canary)
    second = _send(client, in_canary, "再说一次")
    assert _run_release(client, first["run_id"]) == canary["id"]
    assert _run_release(client, second["run_id"]) == canary["id"]

    assert _run_release(client, _send(client, in_stable)["run_id"]) == stable["id"]


def test_archiving_canary_returns_traffic_to_stable(client, agent, conversation, monkeypatch):
    provider = _Provider()
    _use(monkeypatch, provider)

    v1 = _manual_version(client, agent["id"])
    stable = _publish(client, agent["id"], v1["id"]).json()
    client.patch(f"/api/v1/agents/{agent['id']}", json={"model": "canary-model"})
    version = client.get(f"/api/v1/agents/{agent['id']}/versions").json()[0]
    canary = _publish(
        client, agent["id"], version["id"], channel="canary", traffic_percent=50
    ).json()

    response = client.delete(f"/api/v1/agents/{agent['id']}/releases/{canary['id']}")
    assert response.status_code == 204

    _send(client, conversation)
    # 撤回灰度后只剩稳定版
    listed = client.get(f"/api/v1/agents/{agent['id']}/releases").json()
    assert [item["id"] for item in listed] == [stable["id"]]
    assert provider.models[-1] == stable["snapshot"]["model"]


def test_stable_release_cannot_be_archived(client, agent):
    v1 = _manual_version(client, agent["id"])
    stable = _publish(client, agent["id"], v1["id"]).json()
    response = client.delete(f"/api/v1/agents/{agent['id']}/releases/{stable['id']}")
    assert response.status_code == 409


# ---------------------------------------------------------------------------
# 权限与隔离
# ---------------------------------------------------------------------------


def test_viewer_cannot_publish(client, agent, make_key):
    version = _manual_version(client, agent["id"])
    viewer = make_key("viewer")
    response = client.post(
        f"/api/v1/agents/{agent['id']}/releases",
        json={"version_id": version["id"]},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_release_is_tenant_scoped(client, agent, tenant_key):
    version = _manual_version(client, agent["id"])
    _publish(client, agent["id"], version["id"])

    other = tenant_key("tenant-b")
    response = client.get(
        f"/api/v1/agents/{agent['id']}/releases",
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404
