"""Opt-in, billable evaluation against explicitly configured local catalog aliases."""

import os
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.tenancy import DEFAULT_TENANT
from app.services.model_providers.registry import get_registry


@pytest.mark.skipif(not os.getenv("PRISM_LIVE_CATALOG"), reason="requires explicit live catalog")
@pytest.mark.parametrize("upgrade", [False, True], ids=["base", "routed"])
def test_live_execution(client, agent, conversation, allow_echo, monkeypatch, upgrade):
    catalog = Path(os.environ["PRISM_LIVE_CATALOG"]).resolve(strict=True)
    base = os.environ["PRISM_LIVE_BASE"]
    strong = os.environ["PRISM_LIVE_STRONG"]
    monkeypatch.setattr(settings, "local_model_catalog_path", str(catalog))
    monkeypatch.setattr(settings, "model_provider", "openai_compatible")
    routes = {"planning": strong, "review": strong, "execution": strong} if upgrade else {}
    monkeypatch.setattr(settings, "execution_model_routes", {DEFAULT_TENANT: {base: routes}})
    for alias in (base, strong):
        assert alias.startswith("local:") and get_registry().route_for(alias)
    assert client.patch("/api/v1/agents/" + agent["id"], json={"model": base}).is_success
    cid = conversation["id"]
    path = "/api/v1/conversations/" + cid
    assert client.put(path + "/controls", json={"turns": 6, "calls": 3, "seconds": 180}).is_success
    response = client.post(
        path + "/messages",
        json={
            "content": "生成一份回显校验报告。先调用 echo 工具回显 PRISM-42；"
            "再计算 17 加 25；最后在回复中列出原样回显值和算式 17+25=42。"
        },
    )
    run = client.get("/api/v1/runs", params={"conversation_id": cid}).json()["items"][0]
    events = client.get("/api/v1/runs/" + run["id"] + "/events?limit=200").json()["items"]
    phases = [e["payload"]["phase"] for e in events if e["type"] == "task.model_routed"]
    criteria = [e["payload"]["criteria"] for e in events if e["type"] == "task.acceptance"]
    verdicts = [e["payload"]["verdict"] for e in events if e["type"] == "task.independent_review"]
    print(
        {
            "upgrade": upgrade,
            "phases": phases,
            "criteria": [len(c) for c in criteria],
            "verdicts": verdicts,
            "calls": run["tool_calls"],
            "error": run.get("error_code"),
        }
    )
    assert response.is_success and run["status"] == "succeeded"
    assert criteria and criteria[0] and verdicts and verdicts[-1] == "pass"
    assert {"planning", "review"} <= set(phases) if upgrade else not phases
    calls = client.get("/api/v1/tool-invocations", params={"run_id": run["id"]}).json()["items"]
    assert any(
        c["tool_name"] == "echo" and c["status"] == "succeeded" and "PRISM-42" in str(c["result"]) for c in calls
    )
    answer = response.json()["assistant_message"]["content"].replace(" ", "")
    assert "PRISM-42" in answer and "17+25=42" in answer
