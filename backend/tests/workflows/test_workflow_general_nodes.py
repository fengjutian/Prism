"""通用流程节点：http / form / delay / subflow。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core.config import settings
from app.workflows import dsl, graph
from app.workflows.dsl import WorkflowSpecError, load
from app.workflows.http_node import HttpPolicyError, fetch_http


def _definition(client, name: str, spec: dict) -> dict:
    response = client.post("/api/v1/workflow-definitions", json={"name": name, "spec": spec})
    assert response.status_code == 201, response.text
    return response.json()


def _run(client, workflow_id: str, payload: dict | None = None) -> dict:
    response = client.post(
        f"/api/v1/workflow-definitions/{workflow_id}/runs",
        json={"input": payload or {}},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _detail(client, execution_id: str) -> dict:
    response = client.get(f"/api/v1/workflow-executions/{execution_id}")
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- DSL


def test_new_node_kinds_are_validated():
    load({"nodes": [{"id": "a", "kind": "http", "url": "https://example.com"}]})
    load({"nodes": [{"id": "a", "kind": "delay", "seconds": 1}]})
    load(
        {
            "nodes": [
                {
                    "id": "a",
                    "kind": "form",
                    "ask": "填一下",
                    "fields": [{"name": "x", "label": "X"}],
                }
            ],
        }
    )
    load({"nodes": [{"id": "a", "kind": "subflow", "workflow": "child"}]})
    assert "form" in dsl.to_mermaid(
        load(
            {
                "nodes": [{"id": "a", "kind": "form", "ask": "x", "fields": [{"name": "x"}]}],
            }
        )
    )

    with pytest.raises(WorkflowSpecError):
        load({"nodes": [{"id": "a", "kind": "http", "url": "ftp://example.com"}]})
    with pytest.raises(WorkflowSpecError):
        load({"nodes": [{"id": "a", "kind": "delay", "seconds": 1, "until": "2030-01-01"}]})
    with pytest.raises(WorkflowSpecError):
        load({"nodes": [{"id": "a", "kind": "form", "ask": "x", "fields": []}]})


# ---------------------------------------------------------------- HTTP


def test_http_node_reads_and_truncates(monkeypatch):
    monkeypatch.setattr(settings, "workflow_http_max_response_bytes", 5)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="hello world", headers={"content-type": "text/plain"})

    result = asyncio.run(
        fetch_http(
            url="https://example.com/api",
            method="POST",
            body={"a": 1},
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )
    )
    assert result["status"] == 200
    assert result["text"] == "hello"
    assert result["truncated"] is True
    assert result["headers"]["content-type"] == "text/plain"


def test_http_does_not_follow_redirects():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

    result = asyncio.run(
        fetch_http(
            url="https://example.com",
            transport=httpx.MockTransport(handler),
            check_dns=False,
        )
    )
    assert result["status"] == 302
    assert result["ok"] is False
    assert result["headers"]["location"].startswith("http://127")


def test_http_blocks_private_addresses():
    with pytest.raises(HttpPolicyError) as error:
        asyncio.run(fetch_http(url="http://127.0.0.1:8000/health"))
    assert error.value.code == "http_blocked"


def test_http_blocks_cgnat_addresses():
    """100.64.0.0/10 不是 private 也不是 reserved，但同样不该被访问。"""
    with pytest.raises(HttpPolicyError) as error:
        asyncio.run(fetch_http(url="http://100.64.0.1/repo.zip"))
    assert error.value.code == "http_blocked"


def test_connected_peer_is_rechecked_after_connect():
    """DNS rebinding 的最后一道：连接建立后复核 socket 的真实对端地址。"""
    from types import SimpleNamespace

    from app.workflows import http_node

    class _Stream:
        def get_extra_info(self, name):
            assert name == "server_addr"
            return ("127.0.0.1", 80)

    with pytest.raises(HttpPolicyError) as error:
        http_node._assert_public_peer(SimpleNamespace(extensions={"network_stream": _Stream()}))
    assert error.value.code == "http_blocked"

    # 拿不到对端地址时 fail-closed，而不是放行。
    with pytest.raises(HttpPolicyError):
        http_node._assert_public_peer(SimpleNamespace(extensions={}))


def test_egress_proxy_env_skips_peer_recheck(monkeypatch):
    """配了出口代理时 socket 对端是代理，不能按「连到私网」误杀。"""
    from app.workflows import http_node

    for name in http_node._PROXY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    assert http_node._egress_proxy_configured() is False

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    assert http_node._egress_proxy_configured() is True


def test_http_blocks_userinfo_and_non_http():
    with pytest.raises(HttpPolicyError):
        asyncio.run(fetch_http(url="https://user:pass@example.com"))
    with pytest.raises(HttpPolicyError):
        asyncio.run(fetch_http(url="file:///etc/passwd"))


# ---------------------------------------------------------------- form


def test_form_suspends_validates_and_resumes(client):
    workflow = _definition(
        client,
        "表单流程",
        {
            "nodes": [
                {
                    "id": "ask",
                    "kind": "form",
                    "ask": "填写信息",
                    "fields": [
                        {"name": "name", "label": "姓名", "required": True},
                        {"name": "count", "label": "数量", "type": "number"},
                    ],
                },
                {"id": "done", "kind": "noop", "input": {"ok": True}},
            ],
            "edges": [{"from": "ask", "to": "done"}],
        },
    )
    execution = _run(client, workflow["id"])
    detail = _detail(client, execution["id"])
    assert detail["status"] == "waiting_form"
    assert detail["form"]["fields"][0]["name"] == "name"

    missing = client.post(f"/api/v1/workflow-executions/{execution['id']}/form", json={"values": {}})
    assert missing.status_code == 422, missing.text

    submitted = client.post(
        f"/api/v1/workflow-executions/{execution['id']}/form",
        json={"values": {"name": "张三", "count": "3"}},
    )
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["status"] == "succeeded"
    assert body["node_outputs"]["ask"]["values"] == {"name": "张三", "count": 3.0}


# ---------------------------------------------------------------- delay


def test_delay_suspends_until_due(client):
    workflow = _definition(
        client,
        "延时流程",
        {
            "nodes": [
                {"id": "wait", "kind": "delay", "seconds": 60},
                {"id": "done", "kind": "noop", "input": {"done": True}},
            ],
            "edges": [{"from": "wait", "to": "done"}],
        },
    )
    execution = _run(client, workflow["id"])
    assert _detail(client, execution["id"])["status"] == "waiting_delay"
    resumed = graph.resume_due_delays(datetime.now(UTC) + timedelta(seconds=120))
    assert resumed >= 1
    detail = _detail(client, execution["id"])
    assert detail["status"] == "succeeded"
    assert detail["node_outputs"]["done"]["done"] is True


# ---------------------------------------------------------------- subflow


def test_subflow_runs_child_and_merges_output(client):
    child = _definition(
        client,
        "子流程",
        {
            "nodes": [{"id": "noop", "kind": "noop", "input": {"child": True}}],
            "output": {"child": "{{noop.child}}"},
        },
    )
    parent = _definition(
        client,
        "父流程",
        {
            "nodes": [
                {"id": "call", "kind": "subflow", "workflow": child["id"], "input": {"topic": "x"}},
                {"id": "done", "kind": "noop", "input": {"ok": True}},
            ],
            "edges": [{"from": "call", "to": "done"}],
            "output": {"child_output": "{{call.output}}"},
        },
    )
    execution = _run(client, parent["id"])
    detail = _detail(client, execution["id"])
    assert detail["status"] == "succeeded", detail
    assert detail["node_outputs"]["call"]["output"]["values"]["child"] is True


def test_subflow_cycle_is_rejected(client):
    first = _definition(
        client,
        "环 A",
        {
            "nodes": [{"id": "call", "kind": "subflow", "workflow": "环 A"}],
        },
    )
    execution = _run(client, first["id"])
    detail = _detail(client, execution["id"])
    assert detail["status"] == "failed"
    assert detail["error_code"] == "subflow_cycle"
