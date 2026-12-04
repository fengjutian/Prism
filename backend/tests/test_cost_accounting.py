"""计费口径（V0.4）：价格表、RunCost 快照、报表金额与覆盖率、平台超管视图。

三条原则：

1. **价格不写死**。仓库里没有单价，价格由 `MODEL_PRICES` 注入；
   价格表坏了只让金额不可用，不能让报表 500。
2. **「算不出来」不等于 0 元**。价格表没有这个模型时 `priced = False`，
   金额记 0 但覆盖率下降——用户能看出这是缺数据，不是免费。
3. **跨租户视图只给平台超管**。普通租户 admin 即使有全部权限也看不到别家账单。
"""

from __future__ import annotations

import json
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.identity.api_keys import ApiKeyService
from app.services.model_providers.model_gateway import ModelReply
from app.services.usage_reporting.pricing import parse_price_table

PRICES = json.dumps(
    {"gpt-4o-mini": {"input": 2.0, "output": 8.0}},
    ensure_ascii=False,
)


class _ScriptedProvider:
    """按脚本依次返回回复：够用来造「有 token / 没 token」的运行。"""

    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)

    async def generate(self, *, model, messages, tools=None):
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        from app.services.model_providers.model_gateway import StreamDone

        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _say(text: str = "答案", *, prompt: int | None = None, completion: int | None = None):
    return ModelReply(
        text=text, prompt_tokens=prompt, completion_tokens=completion
    )


def _send(client, conversation, provider, monkeypatch, content="你好"):
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": content},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _platform_key() -> str:
    """造一把平台超管密钥。**没有 API 能授予它**，只能直接改库（这里就是这么做的）。"""
    with SessionLocal() as db:
        record, raw = ApiKeyService(db).create(
            name=f"platform-{uuid4().hex[:8]}", role="admin"
        )
        record.is_platform_admin = True
        db.commit()
    return raw


# ---------------------------------------------------------------------------
# 价格表
# ---------------------------------------------------------------------------


def test_price_table_computes_micros_from_per_million_prices():
    table = parse_price_table(PRICES)
    # 每百万 token 2.0 / 8.0 → 100 万输入 + 100 万输出 = 10.0 个币种单位
    assert table.cost_micros("gpt-4o-mini", 1_000_000, 1_000_000) == 10_000_000
    # 1000 输入 + 500 输出 = 1000*2 + 500*8 = 6000 微单位 = 0.006
    assert table.cost_micros("gpt-4o-mini", 1000, 500) == 6000


def test_unknown_model_is_none_not_zero():
    table = parse_price_table(PRICES)
    assert table.cost_micros("no-such-model", 1000, 1000) is None


def test_price_table_matches_versioned_model_names():
    table = parse_price_table(PRICES)
    # 价格表写家族名，带日期后缀的模型也要命中
    assert table.cost_micros("gpt-4o-mini-2024-07-18", 1000, 0) == 2000
    assert table.cost_micros("gpt-4o-mini:free", 1000, 0) == 2000


def test_default_price_is_used_as_a_fallback():
    table = parse_price_table(
        json.dumps({"default": {"input": 1.0, "output": 1.0}})
    )
    assert table.cost_micros("anything", 1000, 1000) == 2000


def test_broken_price_table_does_not_raise():
    """价格表坏了只让金额不可用；报表本身不能 500。"""
    for raw in ("", "{not json", "[1,2,3]", json.dumps({"m": {"input": "x"}})):
        table = parse_price_table(raw)
        assert table.cost_micros("m", 10, 10) is None


# ---------------------------------------------------------------------------
# 运行时落库
# ---------------------------------------------------------------------------


def test_run_writes_cost_snapshot(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "model_prices", PRICES)
    provider = _ScriptedProvider([_say(prompt=1000, completion=500)])
    _send(client, conversation, provider, monkeypatch)

    overview = client.get("/api/v1/usage/overview", params={"days": 30}).json()
    assert overview["cost_micros"] == 6000
    assert overview["runs_with_cost"] == 1
    assert overview["cost_coverage"] == 1.0
    assert overview["currency"] == "USD"


def test_run_without_tokens_writes_no_cost_record(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "model_prices", PRICES)
    provider = _ScriptedProvider([_say()])
    _send(client, conversation, provider, monkeypatch)

    overview = client.get("/api/v1/usage/overview", params={"days": 30}).json()
    assert overview["runs_with_usage"] == 0
    assert overview["runs_with_cost"] == 0
    assert overview["cost_micros"] == 0
    assert overview["cost_coverage"] == 0.0


def test_unpriced_model_lowers_coverage_instead_of_looking_free(client, conversation, monkeypatch):
    """模型不在价格表里：金额是 0，但覆盖率必须掉下来，否则会被当成免费。"""
    monkeypatch.setattr(settings, "model_prices", PRICES)
    # 第一次用有价格的模型
    _send(
        client,
        conversation,
        _ScriptedProvider([_say("有价格", prompt=1000, completion=0)]),
        monkeypatch,
        content="第一次",
    )
    # 第二次把 Agent 的模型换成价格表里没有的
    agent_id = conversation["agent_id"]
    client.patch(f"/api/v1/agents/{agent_id}", json={"model": "unknown-model"})
    _send(
        client,
        conversation,
        _ScriptedProvider([_say("没价格", prompt=1000, completion=0)]),
        monkeypatch,
        content="第二次",
    )

    overview = client.get("/api/v1/usage/overview", params={"days": 30}).json()
    assert overview["runs_with_usage"] == 2
    # 只有第一次能定价
    assert overview["runs_with_cost"] == 1
    assert overview["cost_coverage"] == 0.5
    assert overview["cost_micros"] == 2000


# ---------------------------------------------------------------------------
# 时间序列 / 导出
# ---------------------------------------------------------------------------


def test_timeline_carries_cost_per_bucket(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "model_prices", PRICES)
    provider = _ScriptedProvider([_say(prompt=1000, completion=500)])
    _send(client, conversation, provider, monkeypatch)

    timeline = client.get(
        "/api/v1/usage/timeline", params={"days": 2, "bucket": "day"}
    ).json()
    assert sum(item["cost_micros"] for item in timeline) == 6000
    assert sum(item["runs_with_cost"] for item in timeline) == 1


def test_export_includes_cost_columns(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "model_prices", PRICES)
    provider = _ScriptedProvider([_say(prompt=1000, completion=500)])
    _send(client, conversation, provider, monkeypatch)

    response = client.get("/api/v1/usage/export", params={"days": 2, "bucket": "day"})
    assert response.status_code == 200

    sheet = load_workbook(BytesIO(response.content)).worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    header = [str(cell) for cell in rows[0]]
    assert "金额（USD）" in header
    assert "计费覆盖率" in header
    assert "输入 token" in header

    cost_index = header.index("金额（USD）")
    coverage_index = header.index("计费覆盖率")
    total_cost = sum(row[cost_index] or 0 for row in rows[1:])
    assert abs(total_cost - 0.006) < 1e-9
    assert sum(row[coverage_index] or 0 for row in rows[1:]) == 1.0


# ---------------------------------------------------------------------------
# 平台超管
# ---------------------------------------------------------------------------


def test_platform_endpoint_rejects_tenant_admin(client, conversation):
    """普通租户 admin 有全部权限，但没有平台超管标记。"""
    response = client.get("/api/v1/usage/platform", params={"days": 30})
    assert response.status_code == 403
    assert "平台超管" in response.json()["error"]["message"]


def test_platform_endpoint_aggregates_across_tenants(
    client, conversation, tenant_key, monkeypatch
):
    monkeypatch.setattr(settings, "model_prices", PRICES)
    key = _platform_key()

    # 默认租户跑一次
    provider = _ScriptedProvider(
        [_say(prompt=1000, completion=0), _say(prompt=1000, completion=0)]
    )
    _send(client, conversation, provider, monkeypatch, content="默认租户")

    # tenant-b 跑一次
    other = tenant_key("tenant-b")
    headers = {"Authorization": f"Bearer {other}"}
    agent_b = client.post(
        "/api/v1/agents", json={"name": "B 的 Agent"}, headers=headers
    ).json()
    conversation_b = client.post(
        f"/api/v1/agents/{agent_b['id']}/conversations",
        json={"title": "B 的会话"},
        headers=headers,
    ).json()
    client.post(
        f"/api/v1/conversations/{conversation_b['id']}/messages",
        json={"content": "B 的运行"},
        headers=headers,
    )

    response = client.get(
        "/api/v1/usage/platform",
        params={"days": 30},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    tenants = {item["key"] for item in payload["tenants"]}
    assert {"default", "tenant-b"} <= tenants
    assert payload["total"]["runs"] == 2
    assert payload["total"]["cost_micros"] == 4000  # 2 × 1000 tokens × 2.0
    assert payload["currency"] == "USD"


def test_platform_endpoint_is_read_only(client):
    key = _platform_key()
    response = client.post(
        "/api/v1/usage/platform",
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 405
